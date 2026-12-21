"""КТ21: реальный путь приложения после восстановления и повторного запуска."""
import asyncio
import importlib
import shelve
import pytest

from app.database import create_pool

from app.main import app
from test_kt20 import PREFIX, add_book, backup_config, cleanup, list_backups, login, make_backup, web


DEMO_ADMIN = {"email": "admin@example.com", "password": "demo-password"}
DEMO_READER = {"email": "reader1@example.com", "password": "demo-password"}


def test_persistent_demo_sessions_fail_closed_after_real_restore_and_stale_stamp(
    backup_config, monkeypatch, tmp_path,
):
    async def scenario():
        name, _root = backup_config
        monkeypatch.setenv("APP_MODE", "demo")
        monkeypatch.setenv("DEV_PERSIST_SESSIONS", "true")
        main = importlib.import_module("app.main")
        monkeypatch.setattr(main, "BASE_DIR", tmp_path)
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin, DEMO_ADMIN)
                first_token = admin.cookies.get("session")
                first_user = app.state.sessions[first_token]
                marker = app.state.session_stamp_path
                assert not marker.exists() or marker.read_text(encoding="utf-8") == ""
            async with web() as (admin, reader, guest):
                # Before a restoration, a genuine demo session survives a cold startup.
                admin.cookies.set("session", first_token)
                assert (await admin.get("/api/auth/me")).status_code == 200
                await login(reader, DEMO_READER)
                before = await add_book(admin, "КТ21: до копии")
                snapshot = await make_backup(admin)
                later = await add_book(admin, "КТ21: после копии")
                genre = (await admin.get("/api/books/genres")).json()[0]["name"]
                raw = f"title;author;genre;publication_year;copies\nКТ21 импорт;Автор;{genre};;1\n"
                preview = await admin.post(
                    "/api/books/import/preview", content=raw.encode(),
                    headers={"Content-Type": "text/csv"},
                )
                assert preview.status_code == 200, preview.text
                assert preview.json()["ready_count"] == 1
                token = preview.json()["preview_id"]
                assert token in app.state.book_import_previews
                restored = await admin.post(f"{PREFIX}/{snapshot['id']}/restore", json={"confirmed": True})
                assert restored.status_code == 200, restored.text
                assert (await guest.get(f"/api/books/{before}")).status_code == 200
                assert (await guest.get(f"/api/books/{later}")).status_code == 404
                assert (await reader.get("/api/auth/me")).status_code == 401
                assert token not in app.state.book_import_previews
                guest.cookies.set("session", first_token)
                assert (await guest.get("/api/auth/me")).status_code == 401
                marker = app.state.session_stamp_path
                approved_stamp = marker.read_text(encoding="utf-8")
                assert approved_stamp and approved_stamp == await app.state.backup_store.last_completed_restore()
                await login(admin, DEMO_ADMIN)
                rejected = await admin.post("/api/books/import/confirm", json={"preview_id": token})
                assert rejected.status_code == 409
                post_restore_id = await add_book(admin, "КТ21: обычная запись после восстановления")
                await login(reader, DEMO_READER)
                reserved = await reader.post(f"/api/books/{post_restore_id}/reserve")
                assert reserved.status_code == 201, reserved.text
                assert (await reader.get(f"/api/books/{post_restore_id}/availability")).json()["available_count"] == 1

            # Recreate an out-of-date session-store artifact only in the temporary
            # test folder, using a previously issued token from this same demo.
            with shelve.open(str(marker.parent / "sessions")) as archive:
                archive[first_token] = first_user
            marker.write_text("", encoding="utf-8")
            async with web() as (admin, reader, _guest):
                assert marker.read_text(encoding="utf-8") == approved_stamp
                assert first_token not in app.state.sessions
                admin.cookies.set("session", first_token)
                assert (await admin.get("/api/auth/me")).status_code == 401
                await login(admin, DEMO_ADMIN)
                await login(reader, DEMO_READER)
                assert (await admin.get(f"/api/books/{post_restore_id}")).status_code == 200
                assert any(
                    r["id"] == reserved.json()["id"]
                    for r in (await reader.get("/api/me/reservations")).json()
                )
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_incompatible_restoration_does_not_replace_current_schema_or_data(backup_config):
    async def scenario():
        name, _root = backup_config
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                item = await add_book(admin, "КТ21: книга перед изменением схемы")
                original = await make_backup(admin)
                await app.state.pool.execute("ALTER TABLE books ADD COLUMN kt21_fixture_note TEXT")
                await app.state.pool.execute(
                    "UPDATE books SET kt21_fixture_note=$1 WHERE id=$2", "Новая схема и новое значение", item,
                )
                verification = await admin.post(f"{PREFIX}/{original['id']}/verify")
                assert verification.status_code == 409, verification.text
                restored = await admin.post(f"{PREFIX}/{original['id']}/restore", json={"confirmed": True})
                assert restored.status_code == 409, restored.text
                backups = await list_backups(admin)
                assert len(backups) == 1 and backups[0]["id"] == original["id"]
                assert backups[0]["status"] == "invalid"
                assert await app.state.pool.fetchval(
                    "SELECT kt21_fixture_note FROM books WHERE id=$1", item,
                ) == "Новая схема и новое значение"
                assert (await admin.get("/api/auth/me")).status_code == 200
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_startup_rechecks_recovery_under_the_database_lease(backup_config, monkeypatch):
    from app.modules.backups import BackupStore
    import json
    from test_kt20 import cleanup, web

    async def scenario():
        name, root = backup_config
        try:
            original = BackupStore.requires_recovery
            checks = 0

            async def earlier_read_then_interruption(self):
                nonlocal checks
                prior = await original(self)
                checks += 1
                if checks == 1:
                    assert not prior
                    # Simulate the other process reporting an interrupted
                    # target restore after the early read, but before lease.
                    folder = self._folder()
                    assert folder == root / "release" / name
                    row = {"action": "restore", "result": "target_pending", "operation_id": "b" * 32}
                    (folder / "audit.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
                return prior

            monkeypatch.setattr(BackupStore, "requires_recovery", earlier_read_then_interruption)
            with pytest.raises(RuntimeError, match="предыдущего восстановления"):
                async with web():
                    pytest.fail("A stale early read admitted the web server")
            assert checks == 2
            pool = await create_pool(name)
            try:
                assert not await pool.fetchval("SELECT to_regclass('public.users') IS NOT NULL")
            finally:
                await pool.close()
        finally:
            await cleanup(name)
    asyncio.run(scenario())


def test_backup_uses_web_database_target_and_rejects_mismatch(backup_config, monkeypatch):
    async def scenario():
        name, _root = backup_config
        # The fixture already verified the provided cluster is loopback.
        # Both call paths must use the same explicit default, not PGHOST.
        monkeypatch.delenv("DB_HOST")
        monkeypatch.setenv("PGHOST", "unused-host.invalid")
        try:
            async with web() as (admin, _reader, _guest):
                await login(admin)
                before = await add_book(admin, "Исходная книга")
                snapshot = await make_backup(admin)
                after = await add_book(admin, "Маркер текущей базы")
                store = app.state.backup_store
                assert store.host == "127.0.0.1"
                assert store._bound_target[0:2] == ("127.0.0.1", store.port)
                assert store._bound_target[3] == name
                monkeypatch.setattr(store, "_bound_target",
                                    (*store._bound_target[:4], store._bound_target[4] + 1))
                denied = await admin.post(f"{PREFIX}/{snapshot['id']}/restore",
                                          json={"confirmed": True})
                assert denied.status_code == 409, denied.text
                assert not denied.json()["safety_backup_id"]
                assert {r["id"] for r in (await admin.get("/api/books")).json()} == {before, after}
                assert (await admin.get("/api/auth/me")).status_code == 200
        finally:
            await cleanup(name)
    asyncio.run(scenario())
