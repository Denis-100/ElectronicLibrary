import asyncpg
from app.models import Book, BookCopy
from datetime import datetime, timezone
from uuid import uuid4
from app.modules.availability import is_copy_occupied
from app.modules.action_logs import record_action

async def get_book(pool: asyncpg.Pool, book_id: int) -> Book | None:
    if book_id <= 0:
        raise ValueError("ID книги должен быть больше нуля")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM books WHERE id = $1",
            book_id
        )

    if row is None:
        return None

    return Book(**dict(row))


MAX_COPIES_PER_OPERATION = 100


async def lock_book_identity_writes(conn: asyncpg.Connection) -> None:
    """Serialize import's catalogue identity check against ordinary writers."""
    await conn.execute("SELECT pg_advisory_xact_lock(1280197202, 18)")



async def add_book(
    pool: asyncpg.Pool,
    title: str,
    author: str,
    genre_id: int,
    publication_year: int | None = None,
    actor_id: int | None = None,
    *,
    copies_count: int = 0,
    description: str = "",
    cover: bytes | None = None,
    pdf: bytes | None = None,
) -> Book:
    async with pool.acquire() as conn, conn.transaction():
        await lock_book_identity_writes(conn)
        book = await create_book_with_copies(
            conn, title, author, genre_id, publication_year,
            copies_count=copies_count, actor_id=actor_id,
        )

        if description:
            await conn.execute("UPDATE books SET description=$2 WHERE id=$1", book.id, description)
            book.description = description
        if cover or pdf:
            await conn.execute("INSERT INTO book_files(book_id,cover,pdf) VALUES($1,$2,$3)",
                               book.id, cover, pdf)
        return book


async def create_book_with_copies(
    conn: asyncpg.Connection, title: str, author: str, genre_id: int,
    publication_year: int | None = None, *, copies_count: int = 0,
    actor_id: int | None = None,
) -> Book:
    """Create one complete catalogue record using the caller's transaction."""
    title = title.strip()
    author = author.strip()
    if not title or len(title) > 255:
        raise ValueError("Некорректное название книги")
    if not author or len(author) > 255:
        raise ValueError("Некорректное имя автора")
    if not 0 < genre_id <= 2147483647:
        raise ValueError("Некорректный ID жанра")
    if publication_year is not None and not 1 <= publication_year <= 32767:
        raise ValueError("Некорректный год издания")
    validate_copy_count(copies_count, minimum=0)
    if not await conn.fetchval("SELECT EXISTS(SELECT 1 FROM genres WHERE id=$1)", genre_id):
        raise ValueError("Жанр не найден")
    row = await conn.fetchrow(
        "INSERT INTO books (title, author, genre_id, publication_year) "
        "VALUES ($1, $2, $3, $4) RETURNING *",
        title, author, genre_id, publication_year,
    )
    book = Book(**dict(row))
    await record_action(
        conn, action="create_book", entity_type="book", entity_id=book.id,
        user_id=actor_id, new_values=book.model_dump(mode="json"),
    )
    if copies_count:
        await _create_copies(conn, book.id, copies_count, actor_id)
    return book


def validate_copy_count(count: int, *, minimum: int = 1) -> None:
    if type(count) is not int or not minimum <= count <= MAX_COPIES_PER_OPERATION:
        raise ValueError(f"Количество экземпляров должно быть от {minimum} до {MAX_COPIES_PER_OPERATION}")


async def _insert_copy(conn, book_id: int, inventory_number: str) -> BookCopy:
    row = await conn.fetchrow(
        "INSERT INTO book_copies (book_id, inventory_number) VALUES ($1, $2) "
        "ON CONFLICT (inventory_number) DO NOTHING RETURNING *",
        book_id, inventory_number,
    )
    if row is None:
        raise ValueError("Инвентарный номер уже существует")
    return BookCopy(**dict(row))


async def _create_copies(conn, book_id: int, count: int, actor_id: int | None) -> list[BookCopy]:
    copies = []
    for _ in range(count):
        for attempt in range(3):
            part = uuid4().hex[:12].upper()
            try:
                copy = await _insert_copy(conn, book_id, f"ИНВ-{part[:6]}-{part[6:]}")
            except ValueError:
                if attempt == 2:
                    raise
            else:
                copies.append(copy)
                break
    await record_action(
        conn, action="create_copies", entity_type="book", entity_id=book_id,
        user_id=actor_id, new_values={"count": count, "copy_ids": [copy.id for copy in copies]},
    )
    return copies


async def add_copies(pool: asyncpg.Pool, book_id: int, count: int, actor_id: int) -> list[BookCopy]:
    validate_copy_count(count)
    if not 0 < book_id <= 2147483647:
        raise ValueError("Некорректный ID книги")
    async with pool.acquire() as conn, conn.transaction():
        if not await conn.fetchval(
            "SELECT id FROM books WHERE id = $1 AND is_active FOR UPDATE", book_id,
        ):
            raise ValueError("Книга не найдена или архивирована")
        return await _create_copies(conn, book_id, count, actor_id)

async def add_copy(
    pool: asyncpg.Pool,
    book_id: int,
    inventory_number: str
) -> BookCopy:

    inventory_number = inventory_number.strip()

    if book_id <= 0:
        raise ValueError("Некорректный ID книги")

    if not inventory_number or len(inventory_number) > 50:
        raise ValueError("Некорректный инвентарный номер")

    async with pool.acquire() as conn:
        async with conn.transaction():

            book_exist = await conn.fetchval(
                """
                SELECT id FROM books
                WHERE id = $1 AND is_active = TRUE
                FOR UPDATE
                """,
                book_id
            )

            if book_exist is None:
                raise ValueError("Книга не найдена или архивирована")

            return await _insert_copy(conn, book_id, inventory_number)


async def search_books(
    pool: asyncpg.Pool,
    query: str = "",
    genre_id: int | None = None,
    publication_year: int | None = None,
    available: bool | None = None,
    sort_by: str = "title",
    sort_order: str = "asc",
    pdf_only: bool = False
) -> list[Book]:

    query = query.strip()

    if genre_id is not None and genre_id <= 0:
        raise ValueError("Некорректный ID жанра")

    if publication_year is not None:
        if not 1 <= publication_year <= 32767:
            raise ValueError("Некорректный год издания")

    sort_fields = {
        "title": "b.title",
        "author": "b.author",
        "year": "b.publication_year"
    }

    if sort_by not in sort_fields:
        raise ValueError("Некорректное поле сортировки")

    if sort_order not in ("asc", "desc"):
        raise ValueError("Некорректное направление сортировки")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"""
            SELECT b.*
            FROM books b
            WHERE b.is_active = TRUE
            AND (NOT $5::boolean OR EXISTS (
                SELECT FROM book_files WHERE book_id=b.id AND pdf IS NOT NULL
            ))

            AND (
                translate(b.title,'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя') ILIKE translate($1,'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
                OR translate(b.author,'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя') ILIKE translate($1,'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
            )

            AND (
                $2::INTEGER IS NULL
                OR b.genre_id = $2
            )

            AND (
                $3::INTEGER IS NULL
                OR b.publication_year = $3
            )

            AND (
                $4::BOOLEAN IS NULL
                OR $4 = EXISTS (
                    SELECT 1
                    FROM book_copies bc
                    WHERE bc.book_id = b.id
                        AND bc.is_active = TRUE

                        AND NOT EXISTS (
                            SELECT 1 FROM loans l
                            WHERE l.copy_id = bc.id
                                AND l.returned_at IS NULL
                        )

                        AND NOT EXISTS (
                            SELECT 1 FROM reservations r
                            WHERE r.copy_id = bc.id
                                AND r.status = 'active'
                                AND r.expires_at > NOW()
                        )
                )
            )

            ORDER BY
                {sort_fields[sort_by]}
                {sort_order.upper()} NULLS LAST,
                b.id
            """,
            f"%{query}%",
            genre_id,
            publication_year,
            available, pdf_only
        )

    return [Book(**dict(row)) for row in rows]


async def list_available_copies(
    pool: asyncpg.Pool,
    book_id: int
) -> list[BookCopy]:

    if book_id <= 0:
        raise ValueError("Некорректный ID книги")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT bc.*
            FROM book_copies bc
            JOIN books b ON b.id = bc.book_id
            WHERE bc.book_id = $1
                AND bc.is_active = TRUE
                AND b.is_active = TRUE
                AND NOT EXISTS (
                    SELECT 1 FROM loans l
                    WHERE l.copy_id = bc.id
                        AND l.returned_at IS NULL
                )
                AND NOT EXISTS (
                    SELECT 1 FROM reservations r
                    WHERE r.copy_id = bc.id
                        AND r.status = 'active'
                        AND r.expires_at > NOW()
                )
            ORDER BY bc.id
            """,
            book_id
        )

    return [BookCopy(**dict(row)) for row in rows]


async def update_book(
    pool: asyncpg.Pool,
    book_id: int,
    title: str,
    author: str,
    genre_id: int,
    publication_year: int | None = None,
    description: str | None = None,
    actor_id: int | None = None
) -> Book:

    book = Book(
        id=book_id,
        title=title,
        author=author,
        genre_id=genre_id,
        publication_year=publication_year,
        description=description
    )

    async with pool.acquire() as conn, conn.transaction():
        await lock_book_identity_writes(conn)

        old_row = await conn.fetchrow(
            """
            SELECT * FROM books
            WHERE id = $1 AND is_active = TRUE
            FOR UPDATE
            """,
            book_id
        )

        if old_row is None:
            raise ValueError("Книга не найдена или архивирована")

        try:
            row = await conn.fetchrow(
                """
                UPDATE books
                SET title = $2,
                    author = $3,
                    genre_id = $4,
                    publication_year = $5,
                    description = $6
                WHERE id = $1 AND is_active = TRUE
                RETURNING *
                """,
                book.id,
                book.title,
                book.author,
                book.genre_id,
                book.publication_year,
                book.description
            )

        except asyncpg.ForeignKeyViolationError:
            raise ValueError("Указанный жанр не существует!")

        if row is None:
            raise ValueError("Книга не найдена или архивирована")

        updated_book = Book(**dict(row))

        await record_action(
            conn,
            action="update_book",
            entity_type="book",
            entity_id=book_id,
            user_id=actor_id,
            old_values=dict(old_row),
            new_values=updated_book.model_dump(mode="json")
        )

        return updated_book

async def lock_catalogue_book(conn: asyncpg.Connection, book_id: int):
    # Reserve and issue take this same parent-row lock before checking copies.
    return await conn.fetchrow("SELECT * FROM books WHERE id = $1 FOR UPDATE", book_id)


async def check_circulation(conn: asyncpg.Connection, book_id: int):
    occupied = await conn.fetchval(
        """
        SELECT EXISTS(
            SELECT 1 FROM loans l
            JOIN book_copies bc ON bc.id = l.copy_id
            WHERE bc.book_id = $1
            AND l.returned_at IS NULL
        )
        OR EXISTS(
            SELECT 1 FROM reservations r
            JOIN book_copies bc ON bc.id = r.copy_id
            WHERE bc.book_id = $1
            AND r.status = 'active'
            AND r.expires_at > NOW()
        )
        """,
        book_id,
    )
    if occupied:
        raise ValueError("Нельзя изменить состояние книги с активными выдачами или резервами")


async def archive_locked_book(conn: asyncpg.Connection, book) -> Book:
    """Archive an active row locked by the caller in this transaction."""
    book_id = book["id"]
    await check_circulation(conn, book_id)
    row = await conn.fetchrow(
        "UPDATE books SET is_active = FALSE, archived_at = NOW() WHERE id = $1 RETURNING *", book_id,
    )
    return Book(**dict(row))


async def archive_book(
    pool: asyncpg.Pool,
    book_id: int,
    actor_id: int | None = None,
) -> Book:
    if book_id <= 0:
        raise ValueError("Некорректный ID книги")

    async with pool.acquire() as conn, conn.transaction():
        book = await lock_catalogue_book(conn, book_id)
        if book is None or not book["is_active"]:
            raise ValueError("Книга не найдена или уже архивирована")
        archived_book = await archive_locked_book(conn, book)
        await record_action(
            conn,
            action="archive_book",
            entity_type="book",
            entity_id=book_id,
            user_id=actor_id,
            old_values=dict(book),
            new_values=archived_book.model_dump(mode="json"),
        )
        return archived_book


async def get_copy(
        pool: asyncpg.Pool,
        copy_id: int
        ) -> BookCopy | None:

    if copy_id <= 0:
        raise ValueError("Некорректный ID экземпляра")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM book_copies WHERE id = $1",
            copy_id
        )

    if row is None:
        return None

    return BookCopy(**dict(row))


async def list_copies(
        pool: asyncpg.Pool,
        query: str = "",
        book_id: int | None = None,
        is_active: bool | None = None
) -> list[BookCopy]:

    query = query.strip()

    if book_id is not None and book_id <= 0:
        raise ValueError("Некорректный ID книги")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM book_copies
            WHERE inventory_number ILIKE $1
            AND (
                $2::INTEGER IS NULL
                OR book_id = $2
            )
            AND (
                $3::BOOLEAN IS NULL
                OR is_active = $3
            )
            ORDER BY id
            """,
            f"%{query}%",
            book_id,
            is_active
        )

    return [BookCopy(**dict(row)) for row in rows]


async def update_copy(
        pool: asyncpg.Pool,
        copy_id: int,
        inventory_number: str
) -> BookCopy:

    inventory_number = inventory_number.strip()

    if copy_id <= 0:
        raise ValueError("Некорректный ID экземпляра")

    if not inventory_number or len(inventory_number) > 50:
        raise ValueError("Некорректный инвентарный номер")

    async with pool.acquire() as conn:
        try:
            row = await conn.fetchrow(
                """
                UPDATE book_copies
                SET inventory_number = $2
                WHERE id = $1 AND is_active = TRUE
                RETURNING *
                """,
                copy_id,
                inventory_number
            )

        except asyncpg.UniqueViolationError:
            raise ValueError("Инвентарный номер уже существует")

    if row is None:
        raise ValueError("Экземпляр не найден или архивирован")

    return BookCopy(**dict(row))


async def archive_copy(
        pool: asyncpg.Pool,
        copy_id: int
) -> BookCopy:

    if copy_id <= 0:
        raise ValueError("Некорректный ID экземпляра")

    async with pool.acquire() as conn:
        async with conn.transaction():

            copy = await conn.fetchrow(
                """
                SELECT * FROM book_copies
                WHERE id = $1 AND is_active = TRUE
                FOR UPDATE
                """,
                copy_id
            )

            if copy is None:
                raise ValueError("Экземпляр не найден или уже архивирован")

            occupied = await is_copy_occupied(
                conn,
                copy_id,
                datetime.now(timezone.utc)
            )

            if occupied:
                raise ValueError("Нельзя архивировать занятый экземпляр")

            row = await conn.fetchrow(
                """
                UPDATE book_copies
                SET is_active = FALSE
                WHERE id = $1
                RETURNING *
                """,
                copy_id
            )

            return BookCopy(**dict(row))

async def staff_book_copy_counts(pool: asyncpg.Pool) -> list[dict]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("""
            SELECT b.id AS book_id, count(bc.id) AS total_count,
                   count(bc.id) FILTER (
                       WHERE NOT EXISTS (
                           SELECT 1 FROM loans l
                           WHERE l.copy_id=bc.id AND l.returned_at IS NULL
                       ) AND NOT EXISTS (
                           SELECT 1 FROM reservations r WHERE r.copy_id=bc.id
                           AND r.status='active' AND r.expires_at > NOW()
                       )
                   ) AS available_count
            FROM books b
            LEFT JOIN book_copies bc ON bc.book_id=b.id AND bc.is_active
            WHERE b.is_active GROUP BY b.id ORDER BY b.id
        """)
    return [dict(row) for row in rows]
