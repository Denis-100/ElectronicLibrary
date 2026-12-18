"""КТ12: проверки прав и принадлежности данных через настоящий HTTP API."""
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager

import httpx

from app.main import app
from app.modules.catalog import add_copy
from app.test_database import temporary_database


@asynccontextmanager
async def accounts():
    async with temporary_database() as pool, AsyncExitStack() as stack:
        app.state.pool = pool
        app.state.sessions = {}
        clients = {}
        ids = {}
        for role in ("guest", "reader", "other", "librarian", "admin"):
            client = await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver"
            ))
            clients[role] = client
            if role == "guest":
                continue
            data = {"email": f"{role}@example.com", "password": "TestPassword123"}
            response = await client.post("/api/auth/register", json={
                **data, "full_name": role, "role": "admin"
            })
            assert response.status_code == 201
            assert response.json()["role"] == "reader"
            ids[role] = response.json()["id"]
            if role in ("librarian", "admin"):
                await pool.execute("UPDATE users SET role=$1 WHERE id=$2", role, ids[role])
            assert (await client.post("/api/auth/login", json=data)).status_code == 200
        genre = await pool.fetchval("INSERT INTO genres(name) VALUES('Test') RETURNING id")
        yield pool, clients, ids, genre


def test_access_matrix():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            book_data = {"title": "Test", "author": "Author", "genre_id": genre}
            dates = {"start_date": "2026-01-01", "end_date": "2026-12-31"}
            for role, client in clients.items():
                assert (await client.get("/api/books")).status_code == 200
                assert (await client.get("/api/books/export")).status_code == 200
                status = 401 if role == "guest" else 403
                staff = role in ("librarian", "admin")
                assert (await client.get("/api/analytics", params=dates)).status_code == (200 if staff else status)
                assert (await client.get("/api/analytics/export", params=dates)).status_code == (200 if staff else status)
                assert (await client.get("/api/logs")).status_code == (200 if staff else status)
                assert (await client.get("/api/users")).status_code == (200 if role == "admin" else status)
                assert (await client.get("/api/me/reservations")).status_code == (401 if role == "guest" else 200)
                assert (await client.get("/api/me/loans")).status_code == (401 if role == "guest" else 200)
                response = await client.post("/api/books", json=book_data)
                assert response.status_code == (201 if staff else status)
                if staff:
                    book_id = response.json()["id"]
                    assert (await client.put(f"/api/books/{book_id}", json=book_data)).status_code == 200
                    assert (await client.post(f"/api/books/{book_id}/archive")).status_code == 200
                    assert (await client.post(f"/api/books/{book_id}/reserve")).status_code == 403
                else:
                    assert (await client.put("/api/books/1", json=book_data)).status_code == status
                    assert (await client.post("/api/books/1/archive")).status_code == status
                    assert (await client.post("/api/loans", json={"user_id": 1, "copy_id": 1})).status_code == status
                    assert (await client.post("/api/loans/1/return")).status_code == status
                if role != "admin":
                    assert (await client.patch(f"/api/users/{ids['reader']}/role", json={"role": "admin"})).status_code == status
            assert await pool.fetchval("SELECT COUNT(*) FROM books") == 2

    asyncio.run(scenario())


def test_role_change_applies_to_existing_session():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            reader, admin = clients["reader"], clients["admin"]
            url = f"/api/users/{ids['reader']}/role"
            data = {"title": "Role test", "author": "Author", "genre_id": genre}
            assert (await reader.post("/api/books", json=data)).status_code == 403
            book = (await admin.post("/api/books", json=data)).json()
            await add_copy(pool, book["id"], "ROLE-1")
            assert (await reader.post(f"/api/books/{book['id']}/reserve")).status_code == 201
            assert (await admin.patch(url, json={"role": "owner"})).status_code == 422
            assert (await admin.patch(f"/api/users/{ids['admin']}/role", json={"role": "reader"})).status_code == 400
            changed = await admin.patch(url, json={"role": "librarian"})
            assert changed.status_code == 200 and changed.json()["role"] == "librarian"
            assert "password_hash" not in changed.json()
            assert (await reader.get("/api/auth/me")).json()["role"] == "librarian"
            assert (await reader.get("/api/me/reservations")).json()[0]["status"] == "cancelled"
            assert (await reader.post("/api/books", json=data)).status_code == 201
            assert (await reader.get("/api/users")).status_code == 403
            assert (await admin.patch(url, json={"role": "admin"})).status_code == 200
            assert (await reader.get("/api/users")).status_code == 200
            assert (await admin.patch(url, json={"role": "reader"})).status_code == 200
            assert (await reader.post("/api/books", json=data)).status_code == 403
            assert (await reader.get("/api/users")).status_code == 403
            assert await pool.fetchval(
                "SELECT COUNT(*) FROM action_logs WHERE action='change_user_access' AND entity_id=$1",
                ids["reader"]
            ) == 3

    asyncio.run(scenario())


def test_personal_history_and_reservation_ownership():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            reader, other, staff, admin = (clients[key] for key in ("reader", "other", "librarian", "admin"))
            book = (await staff.post("/api/books", json={
                "title": "Shared book", "author": "Author", "genre_id": genre
            })).json()
            copy1 = await add_copy(pool, book["id"], "TEST-1")
            copy2 = await add_copy(pool, book["id"], "TEST-2")
            r1 = await reader.post(f"/api/books/{book['id']}/reserve")
            r2 = await other.post(f"/api/books/{book['id']}/reserve")
            assert r1.status_code == r2.status_code == 201
            r1, r2 = r1.json(), r2.json()
            # Even forged owner query cannot select another user's records.
            own = await reader.get("/api/me/reservations", params={"user_id": ids["other"]})
            assert [r["id"] for r in own.json()] == [r1["id"]]
            assert "user_id" not in own.json()[0]
            assert (await other.post(f"/api/me/reservations/{r1['id']}/cancel")).status_code == 400
            assert (await staff.post(f"/api/me/reservations/{r1['id']}/cancel")).status_code == 403
            assert (await reader.post(f"/api/me/reservations/{r1['id']}/cancel")).status_code == 200
            assert (await reader.get("/api/me/reservations")).json()[0]["status"] == "cancelled"
            assert (await other.get("/api/me/reservations")).json()[0]["status"] == "active"
            own_copy = copy1 if r1["copy_id"] == copy1.id else copy2
            other_copy = copy2 if own_copy == copy1 else copy1
            r = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": own_copy.id})
            s = await admin.post("/api/loans", json={"user_id": ids["other"], "copy_id": other_copy.id})
            assert r.status_code == s.status_code == 201
            loan = r.json()
            data = (await reader.get("/api/me/loans", params={"user_id": ids["other"]})).json()
            assert [l["id"] for l in data] == [loan["id"]]
            assert data[0]["returned_at"] is None and data[0]["overdue_days"] == 0
            assert (await other.post(f"/api/loans/{loan['id']}/return")).status_code == 403
            assert (await staff.post(f"/api/loans/{loan['id']}/return")).status_code == 200
            assert (await reader.get("/api/me/loans")).json()[0]["returned_at"] is not None
            # Blocking disables access to personal data as well.
            assert (await admin.patch(f"/api/users/{ids['reader']}/active", json={"is_active": False})).status_code == 200
            assert (await reader.get("/api/me/loans")).status_code == 401
            assert (await reader.get("/api/me/reservations")).status_code == 401

    asyncio.run(scenario())


def test_staff_circulation_lookup_permissions_and_data():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff, reader = clients["librarian"], clients["reader"]
            for role in ("guest", "reader", "other"):
                for path in ("/api/loans/options", "/api/loans/active"):
                    response = await clients[role].get(path)
                    assert response.status_code == (401 if role == "guest" else 403)
            book = (await staff.post("/api/books", json={
                "title": "Staff circulation", "author": "Author", "genre_id": genre
            })).json()
            copy = await add_copy(pool, book["id"], "STAFF-001")
            assert (await reader.post(f"/api/books/{book['id']}/reserve")).status_code == 201
            result = (await staff.get("/api/loans/options")).json()
            assert {r["id"] for r in result["readers"]} == {ids["reader"], ids["other"]}
            assert set(result["readers"][0]) == {"id", "full_name"}
            assert result["copies"][0]["reserved_for"] == ids["reader"]
            loan = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy.id})
            assert loan.status_code == 201
            assert (await staff.get("/api/loans/options")).json()["copies"] == []
            active = (await clients["admin"].get("/api/loans/active")).json()
            assert active[0]["id"] == loan.json()["id"]
            assert active[0]["inventory_number"] == "STAFF-001"
            assert (await staff.post(f"/api/loans/{loan.json()['id']}/return")).status_code == 200
            assert (await staff.get("/api/loans/active")).json() == []
    asyncio.run(scenario())
