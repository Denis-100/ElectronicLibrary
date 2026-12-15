import asyncio
from pwdlib import PasswordHash
from app.database import create_pool
from app.modules.catalog import add_book, add_copy, get_book, search_books, list_available_copies
from app.modules.reservations import (reserve_book, cancel_reservation, expire_reservations)

from app.models import Genre, Book, BookCopy
from pydantic import ValidationError


def main():
    genre = Genre(
        id=1,
        name="Фантастика"
    )

    book = Book(
        id=1,
        title="1984",
        author="Джордж Оруэлл",
        genre_id=genre.id,
        publication_year=1949
    )

    book_copy = BookCopy(
        id=1,
        book_id=book.id,
        inventory_number="INV-001"
    )

    print(genre)
    print(book)
    print(book_copy)

    print("\nПроверка методов:")

    genre.rename("Антиутопия")
    print(genre.name)

    print(book.matches("ОРУЭЛЛ"))
    print(book.matches("Пушкин"))

    print(book_copy.belongs_to(1))
    print(book_copy.belongs_to(2))

    print("\nПроверка валидации:")

    try:
        genre.rename("")
    except ValidationError:
        print("Ошибка: название жанра не может быть пустым")


async def demo_catalog():
    pool = await create_pool()

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO genres (name)
                VALUES ('Фантастика')
                ON CONFLICT (name) DO NOTHING
                """
            )

            genre_id = await conn.fetchval(
                "SELECT id FROM genres WHERE name = $1",
                "Фантастика"
            )

        book = await add_book(
            pool,
            "1984",
            "Джордж Оруэлл",
            genre_id,
            1949
        )

        print("Добавлена книга:", book)

        book_copy = await add_copy(
            pool,
            book.id,
            f"INV-DEMO-{book.id}"
        )

        print("Добавлен экземпляр:", book_copy)

        found_book = await get_book(pool, book.id)
        print("Найдена книга:", found_book)

        try:
            await add_copy(
                pool,
                book.id,
                book_copy.inventory_number
            )
        except ValueError as e:
            print("Ожидаемая ошибка:", e)


        print("\nПроверка поиска:")

        books = await search_books(pool, "ОРУЭЛЛ")

        for item in books:
            print(item.title, item.author)

        print("Несуществующая книга:")
        print(await search_books(pool, "абракадабра"))

        print("\nДоступные экземпляры:")

        copies = await list_available_copies(pool, book.id)

        for item in copies:
            print(item.inventory_number)

        await demo_reservations(pool, book.id)

    finally:
        await pool.close()


async def demo_reservations(pool, book_id: int):

    hasher = PasswordHash.recommended()
    user_ids = []

    async with pool.acquire() as conn:

        for i in range(3):
            password_hash = await asyncio.to_thread(
                hasher.hash, "demo-password"
            )

            user_id = await conn.fetchval(
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, is_active)
                VALUES ($1, $2, $3, 'reader', $4)
                RETURNING id
                """,
                f"Читатель {i + 1}",
                f"demo-{book_id}-{i}@example.com",
                password_hash,
                i != 2
            )

            user_ids.append(user_id)

    print("\nПроверка резервирования:")

    reservation = await reserve_book(
        pool, user_ids[0], book_id
    )

    print("Успешное резервирование:", reservation)

    try:
        await reserve_book(pool, user_ids[1], book_id)
    except ValueError as e:
        print("Ожидаемая ошибка:", e)
    else:
        raise AssertionError("Удалось зарезервировать занятый экземпляр")

    try:
        await reserve_book(pool, user_ids[2], book_id)
    except ValueError as e:
        print("Ожидаемая ошибка:", e)
    else:
        raise AssertionError("Заблокированный читатель создал резерв")

    cancelled = await cancel_reservation(
        pool, user_ids[0], reservation.id
    )

    print("Статус после отмены:", cancelled.status)

    print("Доступные экземпляры после отмены:")
    print(await list_available_copies(pool, book_id))

    # Создаём резерв, срок которого уже истёк
    async with pool.acquire() as conn:
        expired_id = await conn.fetchval(
            """
            INSERT INTO reservations
                (user_id, copy_id, created_at, expires_at, status)
            VALUES (
                $1, $2,
                NOW() - INTERVAL '49 hours',
                NOW() - INTERVAL '1 hour',
                'active'
            )
            RETURNING id
            """,
            user_ids[0],
            reservation.copy_id
        )

    print("Обновлено резервирований:",
          await expire_reservations(pool))

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            expired_id
        )

    print("Статус истёкшего резерва:", status)

if __name__ == "__main__":
    main()
    asyncio.run(demo_catalog())