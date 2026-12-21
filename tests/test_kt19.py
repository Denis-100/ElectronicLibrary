"""КТ19: массовые операции через HTTP на отдельной PostgreSQL."""
import asyncio

from test_kt12 import accounts

PREFIX = "/api/books/bulk"


async def book(client, genre, title, *, copies=1):
    response = await client.post("/api/books", json={
        "title": title, "author": "Автор", "genre_id": genre, "copies_count": copies,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def bulk(client, action, ids, **extra):
    return await client.post(
        f"{PREFIX}/{action}", json={"book_ids": ids, "confirmed": True, **extra},
    )


async def output(response):
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    value = response.json()
    rows = value["rows"]
    for field in ("updated", "unchanged", "rejected"):
        assert value[f"{field}_count"] == sum(row["status"] == field for row in rows)
    return rows


def test_bulk_archive_partial_result_history_and_retry():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff, reader = clients["librarian"], clients["reader"]
            reserve_book, issue_book, free_book = [
                await book(staff, genre, title) for title in ("Резерв", "Выдача", "Свободна")
            ]
            reserved = await reader.post(f"/api/books/{reserve_book}/reserve")
            assert reserved.status_code == 201
            copy = await pool.fetchval("SELECT id FROM book_copies WHERE book_id=$1", issue_book)
            loan = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy})
            assert loan.status_code == 201
            missing = 2147483647
            outcome = await output(await bulk(staff, "archive", [issue_book, free_book, reserve_book, missing]))
            assert [(r["book_id"], r["status"]) for r in outcome] == [
                (issue_book, "rejected"), (free_book, "updated"),
                (reserve_book, "rejected"), (missing, "rejected"),
            ]
            assert all(r["reason"] for r in outcome if r["status"] == "rejected")
            assert await pool.fetchval("SELECT count(*) FROM books WHERE is_active") == 2
            assert await pool.fetchval("SELECT count(*) FROM book_copies") == 3
            assert await pool.fetchval("SELECT count(*) FROM loans WHERE returned_at IS NULL") == 1
            assert await pool.fetchval("SELECT count(*) FROM reservations WHERE status='active'") == 1
            replay = await output(await bulk(staff, "archive", [free_book]))
            assert replay == [{"book_id": free_book, "status": "unchanged", "reason": "Книга уже в архиве"}]
            audited = await pool.fetch(
                "SELECT entity_id, user_id, result, old_values, new_values, details "
                "FROM action_logs WHERE action='bulk_archive_book' ORDER BY id"
            )
            assert [(r["entity_id"], r["result"]) for r in audited] == [
                (issue_book, "failure"), (free_book, "success"), (reserve_book, "failure"),
                (missing, "failure"), (free_book, "success"),
            ]
            assert all(r["user_id"] == ids["librarian"] for r in audited)
            assert audited[1]["old_values"] and audited[1]["new_values"] and not audited[1]["details"]
            assert audited[-1]["details"] and not audited[-1]["new_values"]
    asyncio.run(scenario())


def test_bulk_genre_partial_result_invalid_genre_and_noop():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff = clients["admin"]
            a, b = [await book(staff, genre, title) for title in ("Смена", "Архив")]
            assert (await staff.post(f"/api/books/{b}/archive")).status_code == 200
            before = await pool.fetchrow("SELECT * FROM books WHERE id=$1", a)
            new_genre = await pool.fetchval("INSERT INTO genres(name) VALUES('Другой') RETURNING id")
            wrong = await output(await bulk(staff, "genre", [a], genre_id=2147483647))
            assert wrong == [{"book_id": a, "status": "rejected", "reason": "Жанр не найден"}]
            assert await pool.fetchrow("SELECT * FROM books WHERE id=$1", a) == before
            changed = await output(await bulk(staff, "genre", [a, b], genre_id=new_genre))
            assert [r["status"] for r in changed] == ["updated", "rejected"]
            after = await pool.fetchrow("SELECT * FROM books WHERE id=$1", a)
            assert dict(after) == dict(before) | {"genre_id": new_genre}
            assert await pool.fetchval("SELECT genre_id FROM books WHERE id=$1", b) == genre
            replay = await output(await bulk(staff, "genre", [a], genre_id=new_genre))
            assert replay[0]["status"] == "unchanged"
            audit = await pool.fetch(
                "SELECT entity_id, user_id, result, details FROM action_logs "
                "WHERE action='bulk_change_book_genre' ORDER BY id"
            )
            assert [(r["entity_id"], r["result"]) for r in audit] == [
                (a, "failure"), (a, "success"), (b, "failure"), (a, "success"),
            ]
            assert all(r["user_id"] == ids["admin"] for r in audit)
    asyncio.run(scenario())


def test_bulk_routes_require_permissions_strict_ids_and_confirmation():
    async def scenario():
        async with accounts() as (pool, clients, _ids, genre):
            staff = clients["librarian"]
            a = await book(staff, genre, "Полномочия")
            for action, extra in (("archive", {}), ("genre", {"genre_id": genre})):
                for role, expected in (("guest", 401), ("reader", 403)):
                    assert (await bulk(clients[role], action, [a], **extra)).status_code == expected
                for fields in (
                    {"book_ids": [str(a)], "confirmed": True},
                    {"book_ids": [True], "confirmed": True},
                    {"book_ids": [a, a], "confirmed": True},
                    {"book_ids": list(range(1, 102)), "confirmed": True},
                    {"book_ids": [], "confirmed": True},
                    {"book_ids": [a], "confirmed": False},
                    {"book_ids": [a], "confirmed": 1},
                    {"book_ids": [a]},
                ):
                    response = await staff.post(f"{PREFIX}/{action}", json=fields | extra)
                    assert response.status_code == 422, response.text
            assert await pool.fetchval("SELECT is_active FROM books WHERE id=$1", a)
            assert await pool.fetchval("SELECT count(*) FROM action_logs WHERE action LIKE 'bulk_%'") == 0
    asyncio.run(scenario())


def test_bulk_archive_serializes_with_reservation_and_issue():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff, reader, admin = clients["librarian"], clients["reader"], clients["admin"]
            one, two = [await book(staff, genre, title) for title in ("Гонка резерва", "Гонка выдачи")]
            copy = await pool.fetchval("SELECT id FROM book_copies WHERE book_id=$1", two)
            for book_id, do_circulation in (
                (one, reader.post(f"/api/books/{one}/reserve")),
                (two, staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy})),
            ):
                change, circulation = await asyncio.wait_for(asyncio.gather(
                    bulk(admin, "archive", [book_id]), do_circulation,
                ), timeout=10)
                row, = await output(change)
                assert circulation.status_code in (201, 400), circulation.text
                assert (row["status"] == "updated") == (circulation.status_code == 400)
                assert (row["status"] == "rejected") == (circulation.status_code == 201)
                assert await pool.fetchval("SELECT is_active FROM books WHERE id=$1", book_id) == (circulation.status_code == 201)
    asyncio.run(scenario())


def test_bulk_concurrent_archives_one_update_and_genre_does_not_replace_title():
    async def scenario():
        async with accounts() as (pool, clients, _ids, genre):
            staff, admin = clients["librarian"], clients["admin"]
            a = await book(staff, genre, "Один архив")
            results = await asyncio.gather(bulk(staff, "archive", [a]), bulk(admin, "archive", [a]))
            statuses = [(await output(r))[0]["status"] for r in results]
            assert sorted(statuses) == ["unchanged", "updated"]
            b = await book(staff, genre, "Старое название")
            other_genre = await pool.fetchval("INSERT INTO genres(name) VALUES('Другой') RETURNING id")
            update, change = await asyncio.wait_for(asyncio.gather(
                staff.put(f"/api/books/{b}", json={"title": "Новое название", "author": "Автор", "genre_id": genre}),
                bulk(admin, "genre", [b], genre_id=other_genre),
            ), timeout=10)
            assert update.status_code == 200, update.text
            assert (await output(change))[0]["status"] == "updated"
            assert await pool.fetchval("SELECT title FROM books WHERE id=$1", b) == "Новое название"
    asyncio.run(scenario())
