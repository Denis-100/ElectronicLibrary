import asyncpg
from app.models import Book, BookCopy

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


async def add_book(pool: asyncpg.Pool, title: str, author: str, 
                    genre_id: int, publication_year: int | None = None) -> Book:

    title = title.strip()
    author = author.strip()

    if not title or len(title) > 255:
        raise ValueError("Некорректное название книги")
    
    if not author or len(author) > 255:
        raise ValueError("Некорректное имя автора")
    
    if genre_id <= 0:
        raise ValueError("Некорректный ID жанра")
    
    if publication_year is not None:
        if not 1 <= publication_year <= 32767:
            raise ValueError("Некорректный год издания")

    async with pool.acquire() as conn:
        genre_exist = await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM genres WHERE id = $1)",
            genre_id
        )

        if not genre_exist:
            raise ValueError("Жанр не найден")

        row = await conn.fetchrow(
            """
            INSERT INTO books (title, author, genre_id, publication_year)
            VALUES ($1, $2, $3, $4)
            RETURNING *
            """,
            title,
            author,
            genre_id,
            publication_year
        )
    return Book(**dict(row))


async def add_copy(pool: asyncpg.Pool, book_id: int, 
                    inventory_number: str) -> BookCopy:

    inventory_number = inventory_number.strip()

    if book_id <= 0:
        raise ValueError("Некорректный ID книги")

    if not inventory_number or len(inventory_number) > 50:
        raise ValueError("Некорректный инвентарный номер")

    async with pool.acquire() as conn:
        book_exist = await conn.fetchval(
            """
            SELECT EXISTS(
                SELECT 1 FROM books
                WHERE id = $1 AND is_active = TRUE)
            """,
            book_id
        )

        if not book_exist:
            raise ValueError("Книга не найдена или архивирована")

        try:
            row = await conn.fetchrow(
                """
                INSERT INTO book_copies (book_id, inventory_number)
                VALUES ($1, $2)
                RETURNING *
                """,
                book_id,
                inventory_number
            )

        except asyncpg.UniqueViolationError:
            raise ValueError("Инвентарный номер уже существует")

        return BookCopy(**dict(row))


async def search_books(
    pool: asyncpg.Pool,
    query: str = ""
) -> list[Book]:

    query = query.strip()

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM books
            WHERE is_active = TRUE
            AND (
                title ILIKE $1
                OR author ILIKE $1
            )
            ORDER BY title, id
            """,
            f"%{query}%"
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
