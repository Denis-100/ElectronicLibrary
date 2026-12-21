"""КТ17: реальная PostgreSQL, первый запуск, экземпляры и журнал."""
import asyncio
from uuid import uuid4

import pytest

from app.bootstrap import RELEASE_GENRES, prepare_database
from app.database import create_pool
from app.modules.users import authenticate_user
from test_kt12 import accounts

TEST_PASSWORD = "Local-Test-Admin-3819"


def test_release_first_start_concurrent_restart_and_no_demo_data(monkeypatch):
    name = f"library_kt17_{uuid4().hex}"
    monkeypatch.setenv("APP_MODE", "release")
    monkeypatch.setenv("DB_NAME", name)
    monkeypatch.delenv("INITIAL_ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)

    async def scenario():
        server = await create_pool("postgres")
        try:
            # First start creates the DB and refuses to serve until configured.
            with pytest.raises(RuntimeError, match="INITIAL_ADMIN_EMAIL"):
                await prepare_database()
            monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "first@example.com")
            monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", TEST_PASSWORD)
            pool1, pool2 = await asyncio.gather(prepare_database(), prepare_database())
            try:
                for pool, mode, database in (pool1, pool2):
                    assert (mode, database) == ("release", name)
                    assert await pool.fetchval("SELECT count(*) FROM users") == 1
                    assert await pool.fetchval("SELECT count(*) FROM books") == 0
                    names = {row["name"] for row in await pool.fetch("SELECT name FROM genres")}
                    assert names == set(RELEASE_GENRES)
                    assert await pool.fetchval("SELECT count(*) FROM action_logs WHERE action='initialize_admin'") == 1
                user = await authenticate_user(pool1[0], "first@example.com", TEST_PASSWORD)
                assert user.role == "admin" and user.password_hash != TEST_PASSWORD
                await pool1[0].execute("INSERT INTO genres(name) VALUES('Пользовательский жанр')")
                marker = await pool1[0].fetchval(
                    "INSERT INTO books(title,author,genre_id) SELECT 'Старая книга','Автор',id "
                    "FROM genres WHERE name='Пользовательский жанр' RETURNING id"
                )
            finally:
                await pool1[0].close()
                await pool2[0].close()

            monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "unwanted@example.com")
            monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", "changed-but-ignored")
            pool, _, _ = await prepare_database()
            try:
                assert await pool.fetchval("SELECT count(*) FROM users") == 1
                assert await pool.fetchval("SELECT count(*) FROM genres") == len(RELEASE_GENRES) + 1
                assert await pool.fetchval("SELECT title FROM books WHERE id=$1", marker) == "Старая книга"
                assert await pool.fetchval("SELECT password_hash FROM users") == user.password_hash
            finally:
                await pool.close()
        finally:
            await server.execute(f'DROP DATABASE IF EXISTS "{name}"')
            await server.close()

    asyncio.run(scenario())


def test_copies_have_access_control_counts_and_full_circulation():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff, reader, other = (clients[key] for key in ("librarian", "reader", "other"))
            data = {"title": "Экземпляры КТ17", "author": "Автор", "genre_id": genre, "copies_count": 2}
            assert (await reader.post("/api/books", json=data)).status_code == 403
            assert (await staff.post("/api/books", json={**data, "copies_count": 101})).status_code == 422
            made = await staff.post("/api/books", json=data)
            assert made.status_code == 201, made.text
            book_id = made.json()["id"]
            action = f"/api/books/{book_id}/copies"
            assert (await reader.post(action, json={"count": 1})).status_code == 403
            assert (await clients["guest"].get("/api/books/copy-counts")).status_code == 401
            opts = "/api/loans/options?include_email=true"
            assert (await reader.get(opts)).status_code == 403
            options = await staff.get(opts)
            assert options.headers["cache-control"] == "no-store"
            assert next(r for r in options.json()["readers"] if r["id"] == ids["reader"])["email"] == "reader@example.com"
            assert (await staff.post(action, json={"count": True})).status_code == 422
            results = await asyncio.gather(*(staff.post(action, json={"count": 1}) for _ in range(2)))
            assert all(response.status_code == 201 for response in results)
            assert await pool.fetchval("SELECT count(*) FROM book_copies") == 4
            assert await pool.fetchval("SELECT count(DISTINCT inventory_number) FROM book_copies") == 4

            async def expect_counts(available):
                response = await staff.get("/api/books/copy-counts")
                assert response.json() == [{"book_id": book_id, "total_count": 4, "available_count": available}]

            await expect_counts(4)
            reserve = await reader.post(f"/api/books/{book_id}/reserve")
            assert reserve.status_code == 201
            copy = reserve.json()["copy_id"]
            await expect_counts(3)
            blocked_issue = await staff.post("/api/loans", json={"user_id": ids["other"], "copy_id": copy})
            assert blocked_issue.status_code == 400
            wrong_cancel = await other.post(f"/api/me/reservations/{reserve.json()['id']}/cancel")
            assert wrong_cancel.status_code == 400

            loan = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy})
            assert loan.status_code == 201
            await expect_counts(3)
            returned = f"/api/loans/{loan.json()['id']}/return"
            assert (await staff.post(returned)).status_code == 200
            assert (await staff.post(returned)).status_code == 400
            await expect_counts(4)

            failures = await pool.fetch(
                "SELECT action, entity_id, user_id, details FROM action_logs "
                "WHERE result='failure' ORDER BY id"
            )
            assert [(r["action"], r["entity_id"], r["user_id"]) for r in failures] == [
                ("issue_book", copy, ids["librarian"]),
                ("cancel_reservation", reserve.json()["id"], ids["other"]),
                ("return_book", loan.json()["id"], ids["librarian"]),
            ]
            assert all(r["details"] for r in failures)

    asyncio.run(scenario())


def test_blocking_logs_each_automatic_cancellation():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            reader, admin = clients["reader"], clients["admin"]
            reserves = []
            for name in ("Первая", "Вторая"):
                book = await admin.post("/api/books", json={
                    "title": name, "author": "Автор", "genre_id": genre, "copies_count": 1,
                })
                assert book.status_code == 201
                res = await reader.post(f"/api/books/{book.json()['id']}/reserve")
                assert res.status_code == 201
                reserves.append(res.json()["id"])
            url = f"/api/users/{ids['reader']}/active"
            response = await admin.patch(url, json={"is_active": False})
            assert response.status_code == 200, response.text
            assert (await admin.patch(url, json={"is_active": False})).status_code == 200
            logs = await pool.fetch(
                "SELECT entity_id, user_id, details, result FROM action_logs "
                "WHERE action='auto_cancel_reservation' ORDER BY entity_id"
            )
            assert [r["entity_id"] for r in logs] == reserves
            assert all(r["user_id"] == ids["admin"] and r["result"] == "success" and r["details"] for r in logs)
            assert await pool.fetchval("SELECT count(*) FROM reservations WHERE status='cancelled'") == 2

    asyncio.run(scenario())
