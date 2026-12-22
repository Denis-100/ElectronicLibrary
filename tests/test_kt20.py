"""КТ20: реальные pg_dump / pg_restore, исключительно отдельная тестовая PostgreSQL."""
import asyncio
import json
from contextlib import asynccontextmanager
import os
from uuid import uuid4

import httpx
import pytest

from app.database import create_pool
from app.main import app

PREFIX = "/api/admin/backups"
ADMIN = {"email": "kt20-admin@example.com", "password": "KT20-local-test-only-3819"}
READER = {"email": "kt20-reader@example.com", "password": "KT20-local-test-only-3820"}


@pytest.fixture
def backup_config(monkeypatch, tmp_path):
    if os.getenv("ELIB_TEST_ISOLATED_PG") != "1":
        pytest.skip("КТ20 требует отдельный PostgreSQL тестовый кластер (ELIB_TEST_ISOLATED_PG=1)")
    if os.getenv("DB_HOST") not in {"127.0.0.1", "::1", "localhost"}:
        pytest.fail("Запрещено проверять восстановление на внешней БД")
    if not os.getenv("PG_BIN_DIR"):
        pytest.fail("Для КТ20 требуется PG_BIN_DIR с реальными pg_dump и pg_restore")
    name = f"library_kt20_{uuid4().hex}"
    root = tmp_path / "private-backups"
    monkeypatch.setenv("DB_NAME", name)
    monkeypatch.setenv("APP_MODE", "release")
    monkeypatch.setenv("DEV_PERSIST_SESSIONS", "false")
    monkeypatch.setenv("BACKUP_DIR", str(root))
    monkeypatch.setenv("LIBRARY_BACKUP_DIR", str(root))
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", ADMIN["email"])
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", ADMIN["password"])
    return name, root


@asynccontextmanager
async def web():
    async with app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as admin,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as reader,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as guest,
        ):
            yield admin, reader, guest


async def cleanup(test_db):
    if not test_db.startswith("library_kt20_"):
        raise AssertionError("Разрешена очистка только временной БД КТ20")
    pool = await create_pool("postgres")
    try:
        # Fixed test-only names, with surviving DB pool already closed by lifespan.
        for name in (test_db, test_db + "_demo"):
            await pool.execute(f'DROP DATABASE IF EXISTS "{name}"')
    finally:
        await pool.close()


async def login(client, credentials=ADMIN):
    response = await client.post("/api/auth/login", json=credentials)
    assert response.status_code == 200, response.text


async def add_book(admin, name):
    genres = await admin.get("/api/books/genres")
    assert genres.status_code == 200 and genres.json()
    response = await admin.post("/api/books", json={
        "title": name, "author": "Автор КТ20",
        "genre_id": genres.json()[0]["id"], "copies_count": 2,
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def make_backup(admin):
    response = await admin.post(PREFIX)
    assert response.status_code in (200, 201), response.text
    data = response.json()["backup"]
    assert data["id"] and data["created_at"] and data["verified_at"] and data["size"] > 0
    return data


async def list_backups(admin):
    response = await admin.get(PREFIX)
    assert response.status_code == 200, response.text
    return response.json()["backups"]


async def book_titles(client):
    response = await client.get("/api/books")
    assert response.status_code == 200, response.text
    return {row["title"] for row in response.json()}


def test_backup_restore_real_data_and_invalidates_sessions(backup_config):
    async def scenario():
        name, root = backup_config
        try:
            async with web() as (admin, reader, _guest):
                await login(admin)
                registered = await reader.post("/api/auth/register", json=READER | {"full_name":"Читатель КТ20"})
                assert registered.status_code == 201, registered.text
                await login(reader, READER)
                before = await add_book(admin, "Книга до копии")
                reserve = await reader.post(f"/api/books/{before}/reserve")
                assert reserve.status_code == 201, reserve.text
                inventory = await app.state.pool.fetch(
                    "SELECT inventory_number FROM book_copies WHERE book_id=$1 ORDER BY id", before,
                )
                from io import BytesIO
                from pypdf import PdfWriter
                writer = PdfWriter()
                writer.add_blank_page(150, 150)
                buf = BytesIO()
                writer.write(buf)
                pdf = f"/api/library/files/{before}/pdf"
                assert (await admin.put(pdf, content=buf.getvalue())).is_success
                from PIL import Image
                cover = f"/api/library/files/{before}/cover"
                image = BytesIO()
                Image.new("RGB", (80, 120), "green").save(image, "PNG")
                assert (await admin.put(cover, content=image.getvalue())).is_success
                saved_cover = await reader.get(cover)
                assert saved_cover.is_success and saved_cover.content.startswith(b"\xff\xd8")
                description = f"/api/library/description/{before}"
                review = f"/api/library/reviews/{before}"
                favorite = f"/api/library/favorites/{before}"
                opinion = {"rating": 5, "review": "Проверка восстановления"}
                assert (await admin.put(description, json={"text": "До копии"})).is_success
                assert (await reader.put(review, json=opinion)).is_success
                assert (await reader.put(favorite + "?value=true")).is_success
                original_copy = await make_backup(admin)
                assert (await admin.delete(cover)).is_success
                assert (await reader.get(cover)).status_code == 404
                assert (await admin.put(description, json={"text": "Изменено"})).is_success
                assert (await reader.put(review, json={})).is_success
                assert (await reader.put(favorite + "?value=false")).is_success
                assert (await reader.get(review)).json() == []
                assert not (await reader.get("/api/library/summary")).json()[0]["favorite"]
                assert (await admin.delete(pdf)).is_success
                assert (await reader.get(pdf)).status_code == 404
                verified = await admin.post(f"{PREFIX}/{original_copy['id']}/verify")
                assert verified.status_code == 200, verified.text
                assert verified.json()["backup"]["verified_at"]
                later_id = await add_book(admin, "Книга после копии")
                assert "Книга после копии" in await book_titles(admin)
                outcome = await admin.post(f"{PREFIX}/{original_copy['id']}/restore", json={"confirmed": True})
                assert outcome.status_code == 200, outcome.text
                safety_id = outcome.json()["safety_backup_id"]
                assert safety_id and safety_id != original_copy["id"]
                assert (await admin.get("/api/auth/me")).status_code == 401
                assert (await reader.get("/api/auth/me")).status_code == 401
                assert (await admin.get(PREFIX)).status_code == 401
                assert (await admin.get("/api/health")).json()["database"] is True
                await login(admin)
                await login(reader, READER)
                assert (await reader.get(pdf)).content == buf.getvalue()
                assert (await reader.get(cover)).content == saved_cover.content
                assert (await reader.get("/api/books")).json()[0]["description"] == "До копии"
                restored, = (await reader.get(review)).json()
                assert restored["user_id"] == (await reader.get("/api/auth/me")).json()["id"]
                assert all(restored[k] == v for k, v in opinion.items())
                summary, = (await reader.get("/api/library/summary")).json()
                assert summary["id"] == before and summary["favorite"] is True
                assert summary["pdf"] and summary["cover"]
                backups = {r["id"]: r for r in await list_backups(admin)}
                assert set(backups) == {original_copy["id"], safety_id}
                assert backups[safety_id]["kind"] == "safety"
                assert await book_titles(admin) == {"Книга до копии"}
                assert (await admin.get(f"/api/books/{later_id}")).status_code == 404
                assert await app.state.pool.fetch(
                    "SELECT inventory_number FROM book_copies WHERE book_id=$1 ORDER BY id", before,
                ) == inventory
                assert (await reader.get("/api/me/reservations")).json()[0]["id"] == reserve.json()["id"]
                assert (await admin.post(f"{PREFIX}/{safety_id}/verify")).status_code == 200
                assert "Книга после копии" not in await book_titles(admin)
                journal = root / "release" / name / "audit.jsonl"
                raw = journal.read_text(encoding="utf-8")
                audit = [json.loads(line) for line in raw.splitlines()]
                assert any(row["action"] == "create" for row in audit)
                assert any(row["action"] == "verify" for row in audit)
                assert any(row["action"] == "restore" and row["result"] == "completed" for row in audit)
                assert ADMIN["password"] not in raw and READER["password"] not in raw
            async with web() as (admin, _reader, _guest):
                await login(admin)
                assert await book_titles(admin) == {"Книга до копии"}
                assert {r["id"] for r in await list_backups(admin)} == {original_copy["id"], safety_id}
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_unauthorized_unconfirmed_and_damaged_backup_never_change_live_data(backup_config):
    async def scenario():
        name, root = backup_config
        try:
            async with web() as (admin, reader, guest):
                await login(admin)
                registered = await reader.post("/api/auth/register", json=READER | {"full_name":"Читатель КТ20"})
                assert registered.status_code == 201, registered.text
                await login(reader, READER)
                copy = await make_backup(admin)
                impact_id = copy["id"]
                for client, expected in ((guest, 401), (reader, 403)):
                    assert (await client.get(PREFIX)).status_code == expected
                    assert (await client.post(PREFIX)).status_code == expected
                    assert (await client.post(f"{PREFIX}/{impact_id}/verify")).status_code == expected
                    assert (await client.post(
                        f"{PREFIX}/{impact_id}/restore", json={"confirmed": True}
                    )).status_code == expected
                for invalid in ({}, {"confirmed": False}, {"confirmed": 1}):
                    response = await admin.post(f"{PREFIX}/{impact_id}/restore", json=invalid)
                    assert response.status_code in (400, 422), response.text
                await add_book(admin, "Маркер рабочей тестовой БД")
                archive = root / "release" / name / f"{impact_id}.dump"
                original = archive.read_bytes()
                assert original[:5] == b"PGDMP" and len(original) > 20
                # Preserve the signature and the length to exercise digest verification.
                archive.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                verify = await admin.post(f"{PREFIX}/{impact_id}/verify")
                assert verify.status_code in (409, 503), verify.text
                restore = await admin.post(f"{PREFIX}/{impact_id}/restore", json={"confirmed": True})
                assert restore.status_code in (409, 503), restore.text
                assert "Маркер рабочей тестовой БД" in await book_titles(admin)
                assert (await admin.get("/api/auth/me")).status_code == 200
                assert (await reader.get("/api/auth/me")).status_code == 200
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_backup_list_and_restore_do_not_cross_mode(backup_config, monkeypatch):
    async def scenario():
        name, _root = backup_config
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                private_release = await make_backup(admin)
            with monkeypatch.context() as demo:
                demo.setenv("APP_MODE", "demo")
                async with web() as (admin, _reader, _guest):
                    await login(admin, {"email": "admin@example.com", "password": "demo-password"})
                    assert await list_backups(admin) == []
                    assert (await admin.post(
                        f"{PREFIX}/{private_release['id']}/restore", json={"confirmed": True}
                    )).status_code in (404, 409)
                    private_demo = await make_backup(admin)
                    assert {r["id"] for r in await list_backups(admin)} == {private_demo["id"]}
            async with web() as (admin, _reader, _guest):
                await login(admin)
                assert {r["id"] for r in await list_backups(admin)} == {private_release["id"]}
                assert (await admin.post(
                    f"{PREFIX}/{private_demo['id']}/restore", json={"confirmed": True}
                )).status_code in (404, 409)
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_safety_copy_failure_blocks_concurrent_writes_and_leaves_live_data(backup_config, monkeypatch):
    from app.modules.backups import BackupError, BackupStore

    async def scenario():
        name, root = backup_config
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                await add_book(admin, "Исходная книга")
                snapshot = await make_backup(admin)
                await add_book(admin, "Маркер после копирования")
                entering_safety = asyncio.Event()
                leave_safety = asyncio.Event()
                ordinary_create = BackupStore._create

                async def fail_safety(self, live, purpose):
                    if purpose == "pre_restore":
                        entering_safety.set()
                        await asyncio.wait_for(leave_safety.wait(), 10)
                        raise BackupError("backup_command_failed")
                    return await ordinary_create(self, live, purpose)

                monkeypatch.setattr(BackupStore, "_create", fail_safety)
                restore = asyncio.create_task(admin.post(
                    f"{PREFIX}/{snapshot['id']}/restore", json={"confirmed": True},
                ))
                try:
                    await asyncio.wait_for(entering_safety.wait(), 10)
                    rejected = await asyncio.wait_for(admin.post("/api/books", json={
                        "title": "Недопустимая запись", "author": "Автор",
                        "genre_id": 1, "copies_count": 1,
                    }), 10)
                    assert rejected.status_code in (409, 423, 503), rejected.text
                finally:
                    leave_safety.set()
                    result = await asyncio.wait_for(restore, 10)
                assert result.status_code in (409, 503), result.text
                assert (await admin.get("/api/auth/me")).status_code == 200
                assert await book_titles(admin) == {"Исходная книга", "Маркер после копирования"}
                assert {r["id"] for r in await list_backups(admin)} == {snapshot["id"]}
                audit = [
                    json.loads(line) for line in
                    (root / "release" / name / "audit.jsonl").read_text(encoding="utf-8").splitlines()
                ]
                assert any(row["action"] == "restore" and row["result"] == "failed" for row in audit)
                assert not any(row["action"] == "restore" and row["result"] == "completed" for row in audit)
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_unresolved_restore_marker_blocks_cold_start(backup_config):
    async def scenario():
        name, root = backup_config
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                await make_backup(admin)
                control = root / "release" / name / "audit.jsonl"
            # Failure simulation is only in the disposable sidecar. A pending
            # target restore must survive the web-process restart.
            event = {"action": "restore", "result": "target_pending", "operation_id": "a" * 32}
            with control.open("a", encoding="utf-8") as file:
                file.write(json.dumps(event) + "\n")
            with pytest.raises(RuntimeError, match="предыдущего восстановления"):
                async with web():
                    pytest.fail("The web process exposed an unresolved database")
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_real_target_restore_error_never_leaves_partial_data(backup_config, monkeypatch):
    from app.modules.backups import BackupStore

    async def scenario():
        name, root = backup_config
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                before = await add_book(admin, "Исходная книга")
                snapshot = await make_backup(admin)
                after = await add_book(admin, "Оставить при откате")
                original_restore = BackupStore._restore_archive

                async def real_restore_with_dependency(self, path, database, *, target=False):
                    if target:
                        # Deliberately introduced dependency in the disposable
                        # database, after both staged restores passed. PostgreSQL
                        # must reject DROP in the genuine target transaction.
                        assert database == name
                        await app.state.pool.execute(
                            "CREATE SCHEMA kt20_fault; "
                            "CREATE VIEW kt20_fault.kept_rows AS SELECT id FROM public.books"
                        )
                    return await original_restore(self, path, database, target=target)

                monkeypatch.setattr(BackupStore, "_restore_archive", real_restore_with_dependency)
                response = await admin.post(f"{PREFIX}/{snapshot['id']}/restore", json={"confirmed": True})
                assert response.status_code == 503, response.text
                assert response.json()["safety_backup_id"]
                assert (await admin.get("/api/health")).status_code == 503
                # Inspect the test DB directly when the application is locked.
                ids = await app.state.pool.fetch("SELECT id FROM books ORDER BY id")
                assert [row["id"] for row in ids] == [before, after]
                assert await app.state.pool.fetchval("SELECT count(*) FROM book_copies") == 4
                assert await app.state.pool.fetchval("SELECT count(*) FROM users") == 1
                audit = [json.loads(line) for line in
                         (root / "release" / name / "audit.jsonl").read_text().splitlines()]
                assert [row["result"] for row in audit if row["action"] == "restore"] == [
                    "started", "safety_verified", "target_pending", "unknown",
                ]
        finally:
            await cleanup(name)
    asyncio.run(scenario())
