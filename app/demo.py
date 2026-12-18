import asyncio
from uuid import uuid4
from secrets import token_urlsafe
from pwdlib import PasswordHash

from app.database import create_pool
from app.test_database import temporary_database

from app.modules.catalog import (add_book, add_copy, get_book, search_books, list_available_copies,
                                update_book, archive_book, get_copy, list_copies, update_copy, archive_copy)
from app.modules.reservations import reserve_book, cancel_reservation, expire_reservations
from app.modules.loans import issue_book, return_book, calculate_overdue_days, list_active_loans
from app.modules.users import (register_user, authenticate_user, get_user, list_users, update_user, 
                                set_user_role, set_user_active, validate_email)


from app.models import Genre, Book, BookCopy
from pydantic import ValidationError

async def expect_error(operation):
    try:
        await operation
    except ValueError as e:
        print("Ожидаемый отказ:", e)
    else:
        raise AssertionError("Операция должна была завершиться ошибкой")

    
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
    async with temporary_database() as pool:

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
        await demo_crud(pool, genre_id)
        await demo_users(pool, genre_id)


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
                f"reader{i + 1}@example.com",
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

    print("Обновлено резервирований:", await expire_reservations(pool))

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            expired_id
        )

    print("Статус истёкшего резерва:", status)

    await demo_loans(pool, book_id, user_ids)


async def demo_loans(pool, book_id: int, user_ids: list[int]):

    hasher = PasswordHash.recommended()
    password_hash = await asyncio.to_thread(
        hasher.hash, "demo-password"
    )

    async with pool.acquire() as conn:
        staff_id = await conn.fetchval(
            """
            INSERT INTO users
                (full_name, email, password_hash, role)
            VALUES ($1, $2, $3, 'librarian')
            RETURNING id
            """,
            "Библиотекарь",
            "librarian@example.com",
            password_hash
        )

    print("\nСценарий 1. Резервирование, выдача и возврат")

    books = await search_books(pool, "1984")
    assert any(book.id == book_id for book in books)
    print("Книга найдена")

    reservation = await reserve_book(
        pool, user_ids[0], book_id
    )
    print("Книга зарезервирована")

    loan = await issue_book(
        pool, user_ids[0], reservation.copy_id, staff_id
    )
    print("Книга выдана:", loan)

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            reservation.id
        )

    assert status == "completed"
    print("Статус резервирования:", status)

    loans = await list_active_loans(pool, user_ids[0])
    print("Активных выдач:", len(loans))
    assert len(loans) == 1

    assert not await list_available_copies(pool, book_id)

    returned = await return_book(pool, loan.id, staff_id)
    print("Книга возвращена:", returned.is_returned())

    print("Дней просрочки:", calculate_overdue_days(returned))

    assert returned.is_returned()
    assert calculate_overdue_days(returned) == 0
    assert not await list_active_loans(pool, user_ids[0])
    assert await list_available_copies(pool, book_id)

    print("Сценарий 1 успешно завершён")


    print("\nСценарий 2. Попытка выдачи по чужому резерву")

    books = await search_books(pool, "1984")
    assert any(book.id == book_id for book in books)

    reservation = await reserve_book(
        pool, user_ids[0], book_id
    )

    try:
        await issue_book(
            pool, user_ids[1], reservation.copy_id, staff_id
        )
    except ValueError as e:
        print("Ожидаемая ошибка:", e)
        assert str(e) == "Экземпляр зарезервирован другим читателем"
    else:
        raise AssertionError("Выдача по чужому резерву разрешена")

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            reservation.id
        )

    assert status == "active"
    assert not await list_active_loans(pool, user_ids[1])
    print("Целостность данных сохранена")

    await cancel_reservation(
        pool, user_ids[0], reservation.id
    )
    print("Резервирование отменено")

    loan = await issue_book(
        pool, user_ids[1], reservation.copy_id, staff_id
    )
    print("Книга выдана другому читателю:", loan)

    await return_book(pool, loan.id, staff_id)

    print("Сценарий 2 успешно завершён")


    print("\nДополнительные проверки:")

    try:
        await issue_book(pool, 0, reservation.copy_id, staff_id)
    except ValueError as e:
        print("Некорректный ID:", e)
    else:
        raise AssertionError("Принят некорректный ID")

    try:
        await issue_book(
            pool, user_ids[0], reservation.copy_id, user_ids[1]
        )
    except ValueError as e:
        print("Выдача без прав:", e)
    else:
        raise AssertionError("Читатель смог выдать книгу")

    async with pool.acquire() as conn:
        expired_id = await conn.fetchval(
            """
            INSERT INTO reservations
                (user_id, copy_id, created_at, expires_at, status)
            VALUES (
                $1, $2,
                NOW() - INTERVAL '48 hours',
                NOW(),
                'active'
            )
            RETURNING id
            """,
            user_ids[0],
            reservation.copy_id
        )

    loan = await issue_book(
        pool, user_ids[1], reservation.copy_id, staff_id
    )

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            expired_id
        )

    assert status == "expired"
    print("Выдача после истечения чужого резерва разрешена")

    await return_book(pool, loan.id, staff_id)

    print("Дополнительные проверки пройдены")


async def demo_crud(pool, genre_id: int):

    print("\nПроверка CRUD:")

    book = await add_book(pool, "Тестовая книга", "Автор", genre_id, 2000)

    book = await update_book(pool, book.id, "Новое название", "Новый автор", genre_id, 2010)

    assert book.title == "Новое название"
    assert book.publication_year == 2010
    print(f"Книга отредактирована: {book.title}")

    books = await search_books(
        pool, "Новое название", genre_id
    )

    assert any(item.id == book.id for item in books)
    print("Поиск и фильтрация книг работают")

    book_copy = await add_copy(
        pool, book.id, f"CRUD-{book.id}"
    )

    found_copy = await get_copy(pool, book_copy.id)
    assert found_copy == book_copy
    print("Экземпляр найден")

    book_copy = await update_copy(
        pool, book_copy.id, f"CRUD-NEW-{book.id}"
    )

    copies = await list_copies(
        pool, "CRUD-NEW", book.id, True
    )

    assert book_copy in copies
    print("Редактирование и фильтрация экземпляров работают")

    archived_copy = await archive_copy(pool, book_copy.id)

    print("\nОтрицательные проверки CRUD:")

    # Повторный инвентарный номер
    await expect_error(
        add_copy(pool, book.id, book_copy.inventory_number)
    )

    # Некорректный ID
    await expect_error(
        get_copy(pool, 0)
    )

    # Несуществующий жанр
    async with pool.acquire() as conn:
        invalid_genre_id = await conn.fetchval(
            "SELECT COALESCE(MAX(id), 0) + 1 FROM genres"
        )

    await expect_error(
        update_book(
            pool, book.id, book.title,
            book.author, invalid_genre_id
        )
    )

    # Проверяем, что неудачное изменение не повредило данные
    assert await get_book(pool, book.id) == book

    assert not archived_copy.is_active
    assert not await list_available_copies(pool, book.id)
    print("Экземпляр архивирован")

    archived_book = await archive_book(pool, book.id)

    assert not archived_book.is_active

    books = await search_books(pool, "Новое название")
    assert not any(item.id == book.id for item in books)

    print("Книга архивирована")
    print("ID архивированной книги:", book.id)

    print("Все CRUD-проверки пройдены")


async def demo_users(pool, genre_id: int):

    print("\nПроверка модуля пользователей:")

    suffix = uuid4().hex[:12]
    password = token_urlsafe(24)

    user = await register_user(
        pool,
        "Тестовый читатель",
        f"reader-{suffix}@example.com",
        password
    )

    assert user.role == "reader"
    assert user.password_hash != password
    print("Регистрация работает")

    authenticated = await authenticate_user(
        pool, user.email, password
    )

    assert authenticated.id == user.id
    print("Авторизация работает")

    found_user = await get_user(pool, user.id)
    assert found_user == user
    print("Получение пользователя работает")

    users = await list_users(
        pool, query=user.email,
        role="reader", is_active=True
    )

    assert user in users
    print("Поиск и фильтрация работают")

    user = await update_user(
        pool,
        user.id,
        "Обновлённое имя",
        f"updated-{suffix}@example.com",
        current_password=password
    )

    assert user.full_name == "Обновлённое имя"
    print("Редактирование работает")

    # Создание тестового администратора
    admin = await register_user(
        pool,
        "Тестовый администратор",
        f"admin-{suffix}@example.com",
        token_urlsafe(24)
    )

    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE users SET role = 'admin' WHERE id = $1",
            admin.id
        )

    # Изменение роли
    user = await set_user_role(
        pool, admin.id, user.id, "librarian"
    )

    assert user.role == "librarian"
    print("Изменение роли работает")

    user = await set_user_role(
        pool, admin.id, user.id, "reader"
    )

    # Создание резервирования
    book = await add_book(
        pool, "Проверка блокировки", "Автор", genre_id
    )

    await add_copy(
        pool, book.id, f"USER-{suffix}"
    )

    reservation = await reserve_book(
        pool, user.id, book.id
    )

    # Создаём второй экземпляр той же книги
    second_copy = await add_copy(
        pool, book.id, f"USER-SECOND-{suffix}"
    )

    # Пытаемся повторно зарезервировать книгу
    await expect_error(
        reserve_book(pool, user.id, book.id)
    )

    # Второй экземпляр должен остаться свободным
    available = await list_available_copies(pool, book.id)

    assert second_copy in available

    print("Повторное резервирование запрещено")

    await expect_error(
    archive_copy(pool, reservation.copy_id)
    )

    await expect_error(
        archive_book(pool, book.id)
    )

    found_book = await get_book(pool, book.id)
    found_copy = await get_copy(pool, reservation.copy_id)

    assert found_book is not None
    assert found_copy is not None

    assert found_book.is_active
    assert found_copy.is_active

    # Блокировка пользователя
    user = await set_user_active(
        pool, admin.id, user.id, False
    )

    assert not user.is_active
    print("Блокировка работает")

    async with pool.acquire() as conn:
        status = await conn.fetchval(
            "SELECT status FROM reservations WHERE id = $1",
            reservation.id
        )

    assert status == "cancelled"
    print("Резерв заблокированного читателя отменён")

    # Попытка входа заблокированного пользователя
    try:
        await authenticate_user(pool, user.email, password)
    except ValueError as e:
        print("Вход запрещён:", e)
    else:
        raise AssertionError("Заблокированный пользователь вошёл")

    # Разблокировка
    user = await set_user_active(
        pool, admin.id, user.id, True
    )

    assert user.is_active
    print("Разблокировка работает")

    print("Все проверки модуля пользователей пройдены")


    print("\nДополнительные проверки пользователей:")

    try:
        await register_user(
            pool, "Другой читатель", user.email, password
        )
    except ValueError as e:
        print("Повторный email:", e)
    else:
        raise AssertionError("Разрешена регистрация с одинаковым email")

    try:
        await authenticate_user(pool, user.email, password + "123")
    except ValueError as e:
        print("Неправильный пароль:", e)
    else:
        raise AssertionError("Разрешён вход с неправильным паролем")

    try:
        validate_email("incorrect@domain")
    except ValueError as e:
        print("Некорректный email:", e)
    else:
        raise AssertionError("Принят некорректный email")

    try:
        await set_user_role(pool, user.id, user.id, "admin")
    except ValueError as e:
        print("Повышение собственных прав:", e)
    else:
        raise AssertionError("Читатель смог назначить себя администратором")

    found_user = await get_user(pool, user.id)

    assert found_user is not None
    assert found_user.role == "reader"

    print("Дополнительные проверки пройдены")


if __name__ == "__main__":
    main()
    asyncio.run(demo_catalog())
