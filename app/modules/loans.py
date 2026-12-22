import asyncpg
from datetime import datetime, timedelta, timezone, date
from app.models import Loan
from app.modules.action_logs import record_action
from app.modules.notifications import add_notification


async def issue_book(pool: asyncpg.Pool, user_id: int, copy_id: int, issued_by: int, replace_reservation: int | None = None) -> Loan:

    if user_id <= 0 or copy_id <= 0 or issued_by <= 0:
        raise ValueError("Некорректный ID")

    async with pool.acquire() as conn:
        async with conn.transaction():

            users = await conn.fetch(
                """
                SELECT id, role, is_active FROM users
                WHERE id IN ($1, $2)
                ORDER BY id
                FOR UPDATE
                """,
                user_id,
                issued_by
            )

            users = {user["id"]: user for user in users}

            reader = users.get(user_id)
            staff = users.get(issued_by)

            if not reader or not reader["is_active"] or reader["role"] != "reader":
                raise ValueError("Читатель не найден или недоступен")

            if not staff or not staff["is_active"] or staff["role"] not in ("librarian", "admin"):
                raise ValueError("Недостаточно прав для выдачи книги")

            book = await conn.fetchrow(
                """
                SELECT b.id, b.title FROM books b
                JOIN book_copies bc ON bc.book_id = b.id
                WHERE bc.id = $1 AND b.is_active = TRUE
                FOR UPDATE OF b
                """,
                copy_id
            )

            if book is None:
                raise ValueError("Книга не найдена или архивирована")

            copy_exists = await conn.fetchval(
                """
                SELECT id FROM book_copies
                WHERE id = $1
                    AND book_id = $2
                    AND is_active = TRUE
                FOR UPDATE
                """,
                copy_id,
                book["id"]
            )

            if copy_exists is None:
                raise ValueError("Экземпляр недоступен")

            occupied = await conn.fetchval(
                """
                SELECT EXISTS(
                    SELECT 1 FROM loans
                    WHERE copy_id = $1
                    AND returned_at IS NULL
                )
                """,
                copy_id
            )

            if occupied:
                raise ValueError("Экземпляр уже выдан")

            reservation = await conn.fetchrow(
                """
                SELECT * FROM reservations
                WHERE copy_id = $1
                AND status = 'active'
                FOR UPDATE
                """,
                copy_id
            )

            now = datetime.now(timezone.utc)

            if reservation is not None:

                if reservation["expires_at"] <= now:
                    status = "expired"

                elif reservation["user_id"] == user_id:
                    status = "completed"

                else:
                    raise ValueError(
                        "Экземпляр зарезервирован другим читателем"
                    )

                await conn.execute(
                    """
                    UPDATE reservations
                    SET status = $1
                    WHERE id = $2
                    """,
                    status,
                    reservation["id"]
                )

            other = await conn.fetchval("""
                SELECT r.id FROM reservations r JOIN book_copies c ON c.id=r.copy_id
                WHERE c.book_id=$1 AND r.user_id=$2 AND r.status='active'
                  AND r.expires_at>now() AND r.copy_id<>$3 FOR UPDATE OF r
            """, book["id"], user_id, copy_id)
            if other != replace_reservation:
                raise ValueError("Проверьте резерв читателя и подтвердите замену экземпляра")
            if other:
                await conn.execute("UPDATE reservations SET status='completed' WHERE id=$1",other)
                await record_action(conn,"replace_reservation","reservation",other,issued_by,
                                    new_values={"issued_copy":copy_id})

            library_timezone = timezone(timedelta(hours=3))
            due_date = (
                now.astimezone(library_timezone).date()
                + timedelta(days=14)
            )

            row = await conn.fetchrow(
                """
                INSERT INTO loans
                    (user_id, copy_id, issued_by, issued_at, due_date)
                VALUES ($1, $2, $3, $4, $5)
                RETURNING *
                """,
                user_id,
                copy_id,
                issued_by,
                now,
                due_date
            )

            loan = Loan(**dict(row))

            await record_action(
                conn,
                action="issue_book",
                entity_type="loan",
                entity_id=loan.id,
                user_id=issued_by,
                new_values=loan.model_dump(mode="json")
            )

            await add_notification(conn, user_id, "loan_issued", loan.id, book["title"])

            return loan

async def return_book(pool: asyncpg.Pool, loan_id: int, staff_id: int) -> Loan:

    if loan_id <= 0 or staff_id <= 0:
        raise ValueError("Некорректный ID")

    async with pool.acquire() as conn:
        async with conn.transaction():

            is_staff = await conn.fetchval(
                """
                SELECT is_active AND role IN ('librarian', 'admin')
                FROM users
                WHERE id = $1
                FOR UPDATE
                """,
                staff_id
            )

            if not is_staff:
                raise ValueError("Недостаточно прав для возврата книги")

            old_row = await conn.fetchrow(
                """
                SELECT * FROM loans
                WHERE id = $1 AND returned_at IS NULL
                FOR UPDATE
                """,
                loan_id
            )

            if old_row is None:
                raise ValueError("Выдача не найдена или книга уже возвращена")

            row = await conn.fetchrow(
                """
                UPDATE loans
                SET returned_at = NOW()
                WHERE id = $1
                    AND returned_at IS NULL
                RETURNING *
                """,
                loan_id
            )

            if row is None:
                raise ValueError("Выдача не найдена или книга уже возвращена")

            loan = Loan(**dict(row))

            await record_action(
                conn,
                action="return_book",
                entity_type="loan",
                entity_id=loan.id,
                user_id=staff_id,
                old_values=Loan(**dict(old_row)).model_dump(mode="json"),
                new_values=loan.model_dump(mode="json")
            )

            title = await conn.fetchval(
                """
                SELECT b.title FROM books b
                JOIN book_copies bc ON bc.book_id = b.id
                WHERE bc.id = $1
                """,
                loan.copy_id,
            )
            await add_notification(conn, loan.user_id, "loan_returned", loan.id, title)

            return loan


def calculate_overdue_days(loan: Loan, today: date | None = None) -> int:

    library_timezone = timezone(timedelta(hours=3))

    if loan.returned_at is not None:
        end_date = loan.returned_at.astimezone(library_timezone).date()

    elif today is not None:
        end_date = today

    else:
        end_date = datetime.now(library_timezone).date()

    return max(0, (end_date - loan.due_date).days)


async def list_active_loans(
    pool: asyncpg.Pool,
    user_id: int
) -> list[Loan]:

    if user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    async with pool.acquire() as conn:

        user_exists = await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM users WHERE id = $1)",
            user_id
        )

        if not user_exists:
            raise ValueError("Пользователь не найден")

        rows = await conn.fetch(
            """
            SELECT * FROM loans
            WHERE user_id = $1
                AND returned_at IS NULL
            ORDER BY due_date, id
            """,
            user_id
        )

    return [Loan(**dict(row)) for row in rows]

async def list_user_loans(pool: asyncpg.Pool, user_id: int) -> list[dict]:
    """Личные выдачи и история возвратов без данных других пользователей."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT l.*, b.id AS book_id, b.title, b.author, bc.inventory_number
            FROM loans l
            JOIN book_copies bc ON bc.id = l.copy_id
            JOIN books b ON b.id = bc.book_id
            WHERE l.user_id = $1
            ORDER BY l.issued_at DESC, l.id DESC
            """, user_id
        )
    result = []
    for row in rows:
        loan = Loan(**dict(row))
        result.append({
            "id": loan.id, "book_id": row["book_id"],
            "title": row["title"], "author": row["author"],
            "inventory_number": row["inventory_number"],
            "issued_at": loan.issued_at, "due_date": loan.due_date,
            "returned_at": loan.returned_at,
            "renewed": row["renewed"], "overdue_days": calculate_overdue_days(loan)
        })
    return result


async def circulation_options(pool: asyncpg.Pool, *, include_email: bool = False) -> dict:
    """Минимальные справочники для оформления выдачи сотрудником."""
    async with pool.acquire() as conn:
        readers = await conn.fetch(
            "SELECT id, full_name, CASE WHEN $1::boolean THEN email END AS email "
            "FROM users WHERE role = 'reader' AND is_active ORDER BY full_name, id",
            include_email,
        )
        copies = await conn.fetch(
            """
            SELECT bc.id, bc.inventory_number, b.title, b.author,
                   r.user_id AS reserved_for, r.id AS reservation_id, r.expires_at, b.id AS book_id
            FROM book_copies bc
            JOIN books b ON b.id = bc.book_id
            LEFT JOIN reservations r ON r.copy_id = bc.id
              AND r.status = 'active' AND r.expires_at > NOW()
            WHERE bc.is_active AND b.is_active
              AND NOT EXISTS (
                  SELECT 1 FROM loans l
                  WHERE l.copy_id = bc.id AND l.returned_at IS NULL
              )
            ORDER BY b.title, bc.inventory_number
            """
        )
    return {"readers": [{k: v for k, v in row.items() if k != "email" or include_email} for row in readers],
            "copies": [dict(row) for row in copies]}


async def staff_active_loans(pool: asyncpg.Pool) -> list[dict]:
    """Выдачи, которые сотрудник может принять обратно."""
    rows = await pool.fetch(
        """
        SELECT l.id, l.due_date, b.title, bc.inventory_number, u.full_name, u.id AS reader_id,
            greatest(0,(now() AT TIME ZONE 'Europe/Moscow')::date-l.due_date) AS late
        FROM loans l
        JOIN book_copies bc ON bc.id = l.copy_id
        JOIN books b ON b.id = bc.book_id
        JOIN users u ON u.id = l.user_id
        WHERE l.returned_at IS NULL
        ORDER BY l.due_date, l.id
        """
    )
    return [dict(row) for row in rows]
