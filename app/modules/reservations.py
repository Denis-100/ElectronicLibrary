import asyncpg
from datetime import datetime, timedelta, timezone
from app.models import Reservation
from app.modules.availability import is_copy_occupied
from app.modules.action_logs import record_action
from app.modules.notifications import add_notification

async def reserve_book(pool: asyncpg.Pool, user_id: int, book_id: int) -> Reservation:

    if user_id <= 0 or book_id <= 0:
        raise ValueError("Некорректный ID")

    async with pool.acquire() as conn:
        async with conn.transaction():

            can_reserve = await conn.fetchval(
                """
                SELECT  is_active AND role = 'reader'
                FROM users
                WHERE id = $1
                FOR UPDATE
                """,
                user_id
            )

            if not can_reserve:
                raise ValueError("Читатель не найден или недоступен")

            book_title = await conn.fetchval(
                """
                SELECT title FROM books
                WHERE id = $1 AND is_active = TRUE
                FOR UPDATE
                """,
                book_id
            )

            if book_title is None:
                raise ValueError("Книга не найдена или архивирована")

            copies = await conn.fetch(
                """
                SELECT id FROM book_copies
                WHERE book_id = $1 AND is_active = TRUE
                ORDER BY id
                FOR UPDATE
                """,
                book_id
            )

            now = datetime.now(timezone.utc)

            already_reserved = await conn.fetchval(
                """
                SELECT EXISTS(
                    SELECT 1 FROM reservations r
                    JOIN book_copies bc ON bc.id = r.copy_id
                    WHERE r.user_id = $1
                    AND bc.book_id = $2
                    AND r.status = 'active'
                    AND r.expires_at > $3
                )
                """,
                user_id,
                book_id,
                now
            )

            if already_reserved:
                raise ValueError("Вы уже зарезервировали эту книгу")

            for copy in copies:
                copy_id = copy["id"]

                occupied = await is_copy_occupied(conn, copy_id, now)

                if occupied:
                    continue

                await conn.execute(
                    """
                    UPDATE reservations
                    SET status = 'expired'
                    WHERE copy_id = $1
                    AND status = 'active'
                    AND expires_at <= $2
                    """,
                    copy_id, 
                    now
                )

                row = await conn.fetchrow(
                    """
                    INSERT INTO reservations (user_id, copy_id, created_at, expires_at, status)
                    VALUES ($1, $2, $3, $4, 'active')
                    RETURNING *
                    """,
                    user_id,
                    copy_id,
                    now,
                    now + timedelta(hours=48)
                )

                reservation = Reservation(**dict(row))

                await record_action(
                    conn,
                    action="reserve_book",
                    entity_type="reservation",
                    entity_id=reservation.id,
                    user_id=user_id,
                    new_values=reservation.model_dump(mode="json")
                )

                await add_notification(
                    conn, user_id, "reservation_created", reservation.id, book_title
                )

                return reservation
            raise ValueError("Нет свободных экземпляров")


async def cancel_reservation(
    pool: asyncpg.Pool,
    user_id: int,
    reservation_id: int
) -> Reservation:

    if user_id <= 0 or reservation_id <= 0:
        raise ValueError("Некорректный ID")

    async with pool.acquire() as conn, conn.transaction():
        can_cancel = await conn.fetchval(
            "SELECT is_active AND role = 'reader' FROM users "
            "WHERE id = $1 FOR UPDATE", user_id
        )
        if not can_cancel:
            raise ValueError("Читатель не найден или недоступен")

        old_row = await conn.fetchrow(
            """
            SELECT * FROM reservations
            WHERE id = $1
                AND user_id = $2
                AND status = 'active'
                AND expires_at > NOW()
            FOR UPDATE
            """,
            reservation_id,
            user_id
        )

        if old_row is None:
            raise ValueError(
                "Резервирование не найдено или недоступно для отмены"
            )

        row = await conn.fetchrow(
            """
            UPDATE reservations
            SET status = 'cancelled'
            WHERE id = $1
            RETURNING *
            """,
            reservation_id
        )

        reservation = Reservation(**dict(row))

        await record_action(
            conn,
            action="cancel_reservation",
            entity_type="reservation",
            entity_id=reservation.id,
            user_id=user_id,
            old_values=Reservation(**dict(old_row)).model_dump(mode="json"),
            new_values=reservation.model_dump(mode="json")
        )

        return reservation
async def expire_reservations(pool: asyncpg.Pool) -> int:

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            UPDATE reservations
            SET status = 'expired'
            WHERE status = 'active'
                AND expires_at <= NOW()
            RETURNING id
            """
        )

    return len(rows)

async def list_user_reservations(pool: asyncpg.Pool, user_id: int) -> list[dict]:
    """История владельца, включая истёкшие и отменённые резервы."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT r.id, r.created_at, r.expires_at,
                   CASE WHEN r.status = 'active' AND r.expires_at <= NOW()
                        THEN 'expired' ELSE r.status END AS status,
                   b.id AS book_id, b.title, b.author, bc.inventory_number
            FROM reservations r
            JOIN book_copies bc ON bc.id = r.copy_id
            JOIN books b ON b.id = bc.book_id
            WHERE r.user_id = $1
            ORDER BY r.created_at DESC, r.id DESC
            """, user_id
        )
    return [dict(row) for row in rows]
