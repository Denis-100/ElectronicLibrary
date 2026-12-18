"""КТ11 — интеграционные проверки учётных записей и доступа через HTTP."""

import asyncio

import httpx

from app.main import app
from app.test_database import temporary_database


def test_registration_profile_password_and_logout():
    async def scenario():
        async with temporary_database() as pool:
            app.state.pool = pool
            app.state.sessions = {}
            transport = httpx.ASGITransport(app=app)

            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                registered = await client.post("/api/auth/register", json={
                    "full_name": "Тестовый читатель",
                    "email": " Reader@Example.com ",
                    "password": "12345678"
                })
                assert registered.status_code == 201
                user_id = registered.json()["id"]
                assert registered.json()["email"] == "reader@example.com"
                assert "password_hash" not in registered.json()

                duplicate = await client.post("/api/auth/register", json={
                    "full_name": "Другой читатель",
                    "email": "READER@example.com",
                    "password": "12345678"
                })
                assert duplicate.status_code == 400
                assert (await client.get("/api/auth/me")).status_code == 401
                assert (await client.post("/api/auth/login", json={
                    "email": "reader@example.com",
                    "password": "wrong-password"
                })).status_code == 401

                login = await client.post("/api/auth/login", json={
                    "email": "reader@example.com",
                    "password": "12345678"
                })
                assert login.status_code == 200
                assert (await client.get("/api/auth/me")).json()["id"] == user_id

                name_only = await client.put("/api/auth/me", json={
                    "full_name": "Новое имя",
                    "email": "reader@example.com"
                })
                assert name_only.status_code == 200
                assert name_only.json()["full_name"] == "Новое имя"

                missing_current = await client.put("/api/auth/me", json={
                    "full_name": "Новое имя",
                    "email": "changed@example.com"
                })
                assert missing_current.status_code == 400

                wrong_current = await client.put("/api/auth/me", json={
                    "full_name": "Новое имя",
                    "email": "changed@example.com",
                    "current_password": "not-the-password"
                })
                assert wrong_current.status_code == 400

                updated = await client.put("/api/auth/me", json={
                    "full_name": "Новое имя",
                    "email": "changed@example.com",
                    "current_password": "12345678"
                })
                assert updated.status_code == 200
                assert updated.json()["email"] == "changed@example.com"
                assert "password_hash" not in updated.json()

                assert (await client.post(
                    "/api/auth/change-password", json={
                        "current_password": "incorrect",
                        "new_password": "NewPassword123"
                    }
                )).status_code == 400
                assert (await client.post(
                    "/api/auth/change-password", json={
                        "current_password": "12345678",
                        "new_password": "12345678"
                    }
                )).status_code == 400

                changed = await client.post(
                    "/api/auth/change-password", json={
                        "current_password": "12345678",
                        "new_password": "NewPassword123"
                    }
                )
                assert changed.status_code == 200
                assert (await client.get("/api/auth/me")).status_code == 401

                assert (await client.post("/api/auth/login", json={
                    "email": "changed@example.com",
                    "password": "12345678"
                })).status_code == 401
                assert (await client.post("/api/auth/login", json={
                    "email": "changed@example.com",
                    "password": "NewPassword123"
                })).status_code == 200
                assert (await client.post("/api/auth/logout")).status_code == 200
                assert (await client.get("/api/auth/me")).status_code == 401

            async with pool.acquire() as conn:
                user = await conn.fetchrow(
                    "SELECT email, password_hash FROM users WHERE id=$1", user_id
                )
                assert user["email"] == "changed@example.com"
                assert user["password_hash"].startswith("$argon2id$")
                logs = await conn.fetch(
                    "SELECT action, old_values, new_values "
                    "FROM action_logs WHERE user_id=$1", user_id
                )
                assert "change_password" in {r["action"] for r in logs}
                assert "update_profile" in {r["action"] for r in logs}
                assert all(
                    "password" not in str(r["old_values"]) + str(r["new_values"])
                    for r in logs
                )

    asyncio.run(scenario())


def test_administrator_blocks_and_unblocks_user():
    async def scenario():
        async with temporary_database() as pool:
            app.state.pool = pool
            app.state.sessions = {}
            transport = httpx.ASGITransport(app=app)
            async with (
                httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as admin,
                httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as reader
            ):
                a = await admin.post("/api/auth/register", json={
                    "full_name": "Администратор",
                    "email": "admin@example.com",
                    "password": "AdminPassword123"
                })
                u = await reader.post("/api/auth/register", json={
                    "full_name": "Читатель",
                    "email": "reader@example.com",
                    "password": "ReaderPassword123"
                })
                admin_id = a.json()["id"]
                reader_id = u.json()["id"]

                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE users SET role='admin' WHERE id=$1", admin_id
                    )

                assert (await admin.post("/api/auth/login", json={
                    "email": "admin@example.com",
                    "password": "AdminPassword123"
                })).status_code == 200
                assert (await reader.post("/api/auth/login", json={
                    "email": "reader@example.com",
                    "password": "ReaderPassword123"
                })).status_code == 200

                assert (await reader.get("/api/users")).status_code == 403
                assert (await reader.patch(
                    f"/api/users/{reader_id}/active",
                    json={"is_active": False}
                )).status_code == 403

                users = await admin.get("/api/users", params={"query": "reader"})
                assert users.status_code == 200
                assert len(users.json()) == 1
                assert "password_hash" not in users.json()[0]

                blocked = await admin.patch(
                    f"/api/users/{reader_id}/active",
                    json={"is_active": False}
                )
                assert blocked.status_code == 200
                assert not blocked.json()["is_active"]
                assert (await reader.get("/api/auth/me")).status_code == 401
                assert (await reader.post("/api/auth/login", json={
                    "email": "reader@example.com",
                    "password": "ReaderPassword123"
                })).status_code == 401

                assert (await admin.patch(
                    f"/api/users/{admin_id}/active",
                    json={"is_active": False}
                )).status_code == 400

                unblocked = await admin.patch(
                    f"/api/users/{reader_id}/active",
                    json={"is_active": True}
                )
                assert unblocked.status_code == 200
                assert unblocked.json()["is_active"]
                assert (await reader.post("/api/auth/login", json={
                    "email": "reader@example.com",
                    "password": "ReaderPassword123"
                })).status_code == 200

            async with pool.acquire() as conn:
                events = await conn.fetch(
                    "SELECT old_values, new_values FROM action_logs "
                    "WHERE action='change_user_access' "
                    "AND entity_type='user' AND entity_id=$1", reader_id
                )
                assert len(events) == 2

    asyncio.run(scenario())


def test_reader_cannot_change_another_profile():
    async def scenario():
        async with temporary_database() as pool:
            app.state.pool = pool
            app.state.sessions = {}
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                first = await client.post("/api/auth/register", json={
                    "full_name": "Первый",
                    "email": "first@example.com",
                    "password": "FirstPassword123"
                })
                second = await client.post("/api/auth/register", json={
                    "full_name": "Второй",
                    "email": "second@example.com",
                    "password": "SecondPassword123"
                })
                assert first.status_code == second.status_code == 201
                assert (await client.post("/api/auth/login", json={
                    "email": "first@example.com",
                    "password": "FirstPassword123"
                })).status_code == 200

                response = await client.put("/api/auth/me", json={
                    "full_name": "Первый обновлён",
                    "email": "first@example.com",
                    "id": second.json()["id"]
                })
                assert response.status_code == 200
                assert response.json()["id"] == first.json()["id"]
                async with pool.acquire() as conn:
                    actual = await conn.fetchval(
                        "SELECT full_name FROM users WHERE id=$1",
                        second.json()["id"]
                    )
                    assert actual == "Второй"
                assert (await client.patch(
                    f"/api/users/{second.json()['id']}/active",
                    json={"is_active": False}
                )).status_code == 403

    asyncio.run(scenario())
