import asyncio
import pytest
from datetime import date

from app.test_database import temporary_database
from app.modules.users import register_user, get_user, set_user_role, set_user_active
from app.modules.catalog import (add_book, add_copy, list_available_copies, get_book, update_book, archive_book, search_books)
from app.modules.reservations import reserve_book
from app.models import Reservation
from app.modules.analytics import get_statistics
from app.modules.action_logs import get_action_logs, record_action
from app.modules.reservations import cancel_reservation
from app.modules.loans import issue_book, return_book

def test_duplicate_reservation():

    async def scenario():

        async with temporary_database() as pool:

            async with pool.acquire() as conn:
                genre_id = await conn.fetchval(
                    """
                    INSERT INTO genres (name)
                    VALUES ('Фантастика')
                    RETURNING id
                    """
                )

            user = await register_user(
                pool,
                "Тестовый читатель",
                "reader@example.com",
                "TestPassword123"
            )

            book = await add_book(
                pool, "1984", "Джордж Оруэлл", genre_id
            )

            await add_copy(pool, book.id, "INV-001")
            second_copy = await add_copy(pool, book.id, "INV-002")

            await reserve_book(pool, user.id, book.id)

            with pytest.raises(
                ValueError,
                match="Вы уже зарезервировали эту книгу"
            ):
                await reserve_book(pool, user.id, book.id)

            available = await list_available_copies(pool, book.id)

            assert available == [second_copy]

    asyncio.run(scenario())

def test_last_admin_protection():

    async def scenario():

        async with temporary_database() as pool:

            admin = await register_user(
                pool,
                "Администратор",
                "admin@example.com",
                "TestPassword123"
            )

            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE users SET role = 'admin' WHERE id = $1",
                    admin.id
                )

            with pytest.raises(ValueError):
                await set_user_active(
                    pool, admin.id, admin.id, False
                )

            with pytest.raises(ValueError):
                await set_user_role(
                    pool, admin.id, admin.id, "reader"
                )

            found = await get_user(pool, admin.id)

            assert found is not None
            assert found.is_active
            assert found.role == "admin"

    asyncio.run(scenario())

def test_concurrent_reservation():

    async def scenario():

        async with temporary_database() as pool:

            async with pool.acquire() as conn:
                genre_id = await conn.fetchval(
                    """
                    INSERT INTO genres (name)
                    VALUES ('Фантастика')
                    RETURNING id
                    """
                )

            first_user = await register_user(
                pool, "Первый читатель",
                "first@example.com", "TestPassword123"
            )

            second_user = await register_user(
                pool, "Второй читатель",
                "second@example.com", "TestPassword123"
            )

            book = await add_book(
                pool, "1984", "Джордж Оруэлл", genre_id
            )

            await add_copy(pool, book.id, "INV-001")

            results = await asyncio.gather(
                reserve_book(pool, first_user.id, book.id),
                reserve_book(pool, second_user.id, book.id),
                return_exceptions=True
            )

            successful = [
                result for result in results
                if isinstance(result, Reservation)
            ]

            failed = [
                result for result in results
                if isinstance(result, ValueError)
            ]

            assert len(successful) == 1
            assert len(failed) == 1

            assert str(failed[0]) == "Нет свободных экземпляров"

            async with pool.acquire() as conn:
                count = await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM reservations
                    WHERE status = 'active'
                    """
                )

            assert count == 1

    asyncio.run(scenario())

def test_book_crud():

    async def scenario():

        async with temporary_database() as pool:

            async with pool.acquire() as conn:
                genre_id = await conn.fetchval(
                    """
                    INSERT INTO genres (name)
                    VALUES ('Фантастика')
                    RETURNING id
                    """
                )

            book = await add_book(
                pool, "1984", "Джордж Оруэлл", genre_id
            )

            saved = await get_book(pool, book.id)

            assert saved == book

            await update_book(
                pool,
                book.id,
                "Новое название",
                book.author,
                genre_id
            )

            updated = await get_book(pool, book.id)

            assert updated is not None
            assert updated.title == "Новое название"

            await archive_book(pool, book.id)

            archived = await get_book(pool, book.id)

            assert archived is not None
            assert not archived.is_active

            found = await search_books(pool, "Новое название")

            assert found == []

            with pytest.raises(
                ValueError,
                match="Книга не найдена или архивирована"
            ):
                await add_copy(pool, book.id, "INV-001")

    asyncio.run(scenario())

def test_catalog_filters():

    async def scenario():

        async with temporary_database() as pool:

            async with pool.acquire() as conn:
                fiction_id = await conn.fetchval(
                    "INSERT INTO genres(name) VALUES ('Фантастика') RETURNING id"
                )

                novel_id = await conn.fetchval(
                    "INSERT INTO genres(name) VALUES ('Роман') RETURNING id"
                )

            first = await add_book(
                pool, "1984", "Джордж Оруэлл", fiction_id, 1949
            )

            second = await add_book(
                pool, "Дюна", "Фрэнк Герберт", fiction_id, 1965
            )

            third = await add_book(
                pool, "Три товарища", "Эрих Мария Ремарк", novel_id, 1936
            )

            await add_copy(pool, first.id, "TEST-001")

            assert await search_books(pool, "Оруэлл") == [first]
            assert await search_books(pool, "Дюна") == [second]

            assert await search_books(
                pool, genre_id=fiction_id
            ) == [first, second]

            assert await search_books(
                pool, genre_id=fiction_id,
                publication_year=1949,
                available=True
            ) == [first]

            assert await search_books(
                pool, available=False,
                sort_by="year",
                sort_order="desc"
            ) == [second, third]

            assert await search_books(
                pool, sort_by="year", sort_order="asc"
            ) == [third, first, second]

            assert await search_books(pool, "Нет такой книги") == []

            with pytest.raises(ValueError):
                await search_books(pool, sort_by="unknown")

    asyncio.run(scenario())

def test_analytics():

    async def scenario():

        async with temporary_database() as pool:

            async with pool.acquire() as conn:

                genre_id = await conn.fetchval(
                    "INSERT INTO genres(name) VALUES ('Фантастика') RETURNING id"
                )

            reader = await register_user(
                pool, "Читатель",
                "reader@example.com", "TestPassword123"
            )

            staff = await register_user(
                pool, "Библиотекарь",
                "staff@example.com", "TestPassword123"
            )

            book = await add_book(
                pool, "1984", "Джордж Оруэлл", genre_id
            )

            copy = await add_copy(pool, book.id, "TEST-001")

            async with pool.acquire() as conn:

                await conn.execute(
                    "UPDATE users SET role = 'librarian' WHERE id = $1",
                    staff.id
                )

                await conn.execute(
                    """
                    INSERT INTO reservations
                        (user_id, copy_id, created_at, expires_at, status)
                    VALUES
                        ($1, $2, '2026-12-01 10:00+03',
                         '2026-12-03 10:00+03', 'completed')
                    """,
                    reader.id,
                    copy.id
                )

                await conn.execute(
                    """
                    INSERT INTO loans
                        (user_id, copy_id, issued_by,
                         issued_at, due_date, returned_at)
                    VALUES
                        ($1, $2, $3, '2026-12-02 10:00+03',
                         '2026-12-16', '2026-12-17 10:00+03')
                    """,
                    reader.id,
                    copy.id,
                    staff.id
                )

            data = await get_statistics(
                pool, date(2026, 12, 1), date(2026, 12, 31)
            )

            assert data["reservations_count"] == 1
            assert data["loans_count"] == 1
            assert data["returns_count"] == 1
            assert data["active_readers_count"] == 1
            assert data["overdue_returns_count"] == 1

            assert data["popular_books"][0]["id"] == book.id
            assert data["popular_books"][0]["count"] == 1

            assert data["genre_statistics"][0]["id"] == genre_id
            assert data["genre_statistics"][0]["count"] == 1

            empty = await get_statistics(
                pool, date(2026, 11, 1), date(2026, 11, 30)
            )

            assert empty["loans_count"] == 0
            assert empty["popular_books"] == []
            assert empty["genre_statistics"] == []

            with pytest.raises(ValueError):
                await get_statistics(
                    pool, date(2026, 12, 31), date(2026, 12, 1)
                )

    asyncio.run(scenario())

def test_action_logs():

    async def scenario():

        async with temporary_database() as pool:

            reader = await register_user(
                pool, "Читатель",
                "reader@example.com", "TestPassword123"
            )

            staff = await register_user(
                pool, "Библиотекарь",
                "staff@example.com", "TestPassword123"
            )

            async with pool.acquire() as conn:

                await conn.execute(
                    "UPDATE users SET role = 'librarian' WHERE id = $1",
                    staff.id
                )

                genre_id = await conn.fetchval(
                    "INSERT INTO genres(name) VALUES ('Фантастика') RETURNING id"
                )

            book = await add_book(
                pool, "1984", "Джордж Оруэлл",
                genre_id, actor_id=staff.id
            )

            await update_book(
                pool, book.id, "Новое название",
                book.author, genre_id, actor_id=staff.id
            )

            copy = await add_copy(pool, book.id, "LOG-001")

            reservation = await reserve_book(
                pool, reader.id, book.id
            )

            await cancel_reservation(
                pool, reader.id, reservation.id
            )

            loan = await issue_book(
                pool, reader.id, copy.id, staff.id
            )

            await return_book(pool, loan.id, staff.id)

            await archive_book(
                pool, book.id, actor_id=staff.id
            )

            logs = await get_action_logs(pool)

            actions = {log["action"] for log in logs}

            assert {
                "register",
                "create_book",
                "update_book",
                "reserve_book",
                "cancel_reservation",
                "issue_book",
                "return_book",
                "archive_book"
            }.issubset(actions)

            updates = await get_action_logs(
                pool,
                action="update_book",
                user_id=staff.id,
                result="success"
            )

            assert len(updates) == 1
            assert updates[0]["old_values"]["title"] == "1984"
            assert updates[0]["new_values"]["title"] == "Новое название"

            returns = await get_action_logs(
                pool, action="return_book"
            )

            assert returns[0]["old_values"]["returned_at"] is None
            assert returns[0]["new_values"]["returned_at"] is not None

            await record_action(
                pool,
                action="login",
                entity_type="user",
                entity_id=None,
                user_id=None,
                result="failure"
            )

            failures = await get_action_logs(
                pool, result="failure"
            )

            assert len(failures) == 1
            assert failures[0]["action"] == "login"

            registrations = await get_action_logs(
                pool, action="register"
            )

            for log in registrations:
                assert "password_hash" not in log["new_values"]
                assert "password" not in log["new_values"]

            assert await get_action_logs(
                pool, action="unknown"
            ) == []

    asyncio.run(scenario())