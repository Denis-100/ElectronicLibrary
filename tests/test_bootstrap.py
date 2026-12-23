"""Проверки переключения режимов и начальной инициализации без PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager

import pytest

from app import bootstrap


class FakeConnection:
    def __init__(self, tables=(), seeded=False):
        self.tables = set(tables)
        self.seeded = seeded
        self.commands = []

    @asynccontextmanager
    async def transaction(self):
        yield

    async def execute(self, sql, *args):
        self.commands.append(sql)
        if "CREATE TABLE users" in sql:
            self.tables.update(bootstrap.REQUIRED_TABLES)
        if "INSERT INTO demo_bootstrap" in sql:
            self.seeded = True

    async def fetch(self, sql, *args):
        return [{"tablename": table} for table in sorted(self.tables)]

    async def fetchval(self, sql, *args):
        return True if "role = 'admin'" in sql else self.seeded


class FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.closed = False

    @asynccontextmanager
    async def acquire(self):
        yield self.conn

    async def close(self):
        self.closed = True


def test_modes_and_database_names(monkeypatch):
    monkeypatch.setenv("DB_NAME", "electronic_library")
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.delenv("APP_MODE", raising=False)
    assert bootstrap.get_app_mode() == "release"
    assert bootstrap.get_target_database("release") == "electronic_library"
    monkeypatch.setenv("APP_MODE", "demo")
    assert bootstrap.get_app_mode() == "demo"
    assert bootstrap.get_target_database("demo") == "electronic_library_demo"


def test_bad_configuration(monkeypatch):
    monkeypatch.setenv("APP_MODE", "unknown")
    with pytest.raises(RuntimeError, match="APP_MODE"):
        bootstrap.get_app_mode()
    monkeypatch.setenv("DB_NAME", "bad;drop")
    with pytest.raises(RuntimeError, match="DB_NAME"):
        bootstrap.get_target_database("release")
    monkeypatch.setenv("DB_NAME", "postgres")
    with pytest.raises(RuntimeError, match="служебную"):
        bootstrap.get_target_database("release")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    monkeypatch.setenv("DB_HOST", "db.example.com")
    with pytest.raises(RuntimeError, match="локальной"):
        bootstrap.get_target_database("demo")


def test_demo_is_seeded_once(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    for filename in ("schema.sql", *bootstrap.DEMO_SEEDS):
        (tmp_path / filename).write_text(
            "CREATE TABLE users (id INTEGER);" if filename == "schema.sql"
            else f"-- {filename}", encoding="utf-8"
        )
    (tmp_path / "005_archive.sql").write_text((bootstrap.SQL_DIR / "005_archive.sql").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(bootstrap, "SQL_DIR", tmp_path)
    conn = FakeConnection()
    pools = []

    async def open_pool(name):
        assert name == "electronic_library_demo"
        pool = FakePool(conn)
        pools.append(pool)
        return pool

    monkeypatch.setattr(bootstrap, "open_or_create_database", open_pool)

    async def check():
        first = await bootstrap.prepare_database()
        assert first[1:] == ("demo", "electronic_library_demo")
        assert conn.seeded
        assert sum("-- seed_demo" in x for x in conn.commands) == 3
        assert sum("CREATE TABLE users" in x for x in conn.commands) == 1
        await first[0].close()
        second = await bootstrap.prepare_database()
        assert sum("-- seed_demo" in x for x in conn.commands) == 3
        assert sum("CREATE TABLE users" in x for x in conn.commands) == 1
        await second[0].close()

    asyncio.run(check())


def test_release_does_not_seed(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_MODE", "release")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    (tmp_path / "schema.sql").write_text("CREATE TABLE users (id INTEGER);", encoding="utf-8")
    (tmp_path / "005_archive.sql").write_text((bootstrap.SQL_DIR / "005_archive.sql").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(bootstrap, "SQL_DIR", tmp_path)
    conn = FakeConnection()

    async def open_pool(name):
        return FakePool(conn)

    monkeypatch.setattr(bootstrap, "open_or_create_database", open_pool)

    async def check():
        pool, mode, name = await bootstrap.prepare_database()
        assert mode == "release" and name == "electronic_library"
        assert not any("demo" in sql for sql in conn.commands)
        await pool.close()

    asyncio.run(check())


def test_existing_incomplete_database_fails_without_changes(monkeypatch):
    monkeypatch.setenv("APP_MODE", "release")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    conn = FakeConnection(tables={"users", "books"})
    pool = FakePool(conn)

    async def open_pool(name):
        return pool

    monkeypatch.setattr(bootstrap, "open_or_create_database", open_pool)

    with pytest.raises(RuntimeError, match="схема неполная"):
        asyncio.run(bootstrap.prepare_database())

    assert pool.closed
    assert not any("CREATE TABLE" in sql for sql in conn.commands)


def test_create_missing_database(monkeypatch):
    calls = []
    maintenance_conn = FakeConnection()
    maintenance_pool = FakePool(maintenance_conn)
    target_pool = FakePool(FakeConnection())

    async def create_pool(name):
        calls.append(name)
        if name == "postgres":
            return maintenance_pool
        return target_pool

    monkeypatch.setattr(bootstrap, "create_pool", create_pool)

    result = asyncio.run(bootstrap.open_or_create_database("electronic_library"))
    assert result is target_pool
    assert calls == ["postgres", "electronic_library"]
    assert 'CREATE DATABASE "electronic_library"' in maintenance_conn.commands
    assert maintenance_pool.closed


def test_missing_createdb_privilege(monkeypatch):
    class DeniedConnection(FakeConnection):
        async def execute(self, sql, *args):
            if sql.startswith("CREATE DATABASE"):
                raise bootstrap.asyncpg.InsufficientPrivilegeError("denied")
            await super().execute(sql, *args)

    maintenance_pool = FakePool(DeniedConnection())

    async def create_pool(name):
        if name == "postgres":
            return maintenance_pool
        raise bootstrap.asyncpg.InvalidCatalogNameError("database is missing")

    monkeypatch.setattr(bootstrap, "create_pool", create_pool)
    with pytest.raises(RuntimeError, match="CREATEDB"):
        asyncio.run(bootstrap.open_or_create_database("electronic_library"))
    assert maintenance_pool.closed


def test_failed_demo_seed_is_retried(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_MODE", "demo")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    monkeypatch.setenv("DB_HOST", "localhost")
    for filename in ("schema.sql", *bootstrap.DEMO_SEEDS):
        (tmp_path / filename).write_text(
            "CREATE TABLE users (id INTEGER);" if filename == "schema.sql"
            else f"-- {filename}", encoding="utf-8"
        )
    (tmp_path / "005_archive.sql").write_text((bootstrap.SQL_DIR / "005_archive.sql").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(bootstrap, "SQL_DIR", tmp_path)

    class RetryConnection(FakeConnection):
        failure_expected = True

        async def execute(self, sql, *args):
            if sql == "-- seed_demo_activity.sql" and self.failure_expected:
                self.failure_expected = False
                raise RuntimeError("initialization interrupted")
            await super().execute(sql, *args)

    conn = RetryConnection()
    pools = []

    async def open_pool(name):
        pool = FakePool(conn)
        pools.append(pool)
        return pool

    monkeypatch.setattr(bootstrap, "open_or_create_database", open_pool)
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(bootstrap.prepare_database())
    assert pools[0].closed and not conn.seeded

    pool, _, _ = asyncio.run(bootstrap.prepare_database())
    assert conn.seeded
    asyncio.run(pool.close())

def test_existing_database_is_not_created_again(monkeypatch):
    calls = []
    maintenance = FakePool(FakeConnection(seeded=True))
    target = FakePool(FakeConnection())

    async def create_pool(name):
        calls.append(name)
        return maintenance if name == "postgres" else target

    monkeypatch.setattr(bootstrap, "create_pool", create_pool)
    assert asyncio.run(bootstrap.open_or_create_database("electronic_library")) is target
    assert calls == ["postgres", "electronic_library"]
    assert maintenance.closed
    assert not any("CREATE DATABASE" in sql for sql in maintenance.conn.commands)


def test_existing_database_without_maintenance_connect_permission(monkeypatch):
    target = FakePool(FakeConnection())

    async def create_pool(name):
        if name == "postgres":
            raise bootstrap.asyncpg.InsufficientPrivilegeError("no CONNECT")
        return target

    monkeypatch.setattr(bootstrap, "create_pool", create_pool)
    assert asyncio.run(bootstrap.open_or_create_database("electronic_library")) is target


def test_existing_core_schema_applies_pending_migrations_once(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_MODE", "release")
    monkeypatch.setenv("DB_NAME", "electronic_library")
    library = (bootstrap.SQL_DIR / "004_library.sql").read_text(encoding="utf-8")
    (tmp_path / "004_library.sql").write_text(library, encoding="utf-8")
    migration = (bootstrap.SQL_DIR / bootstrap.NOTIFICATIONS_MIGRATION).read_text(encoding="utf-8")
    (tmp_path / bootstrap.NOTIFICATIONS_MIGRATION).write_text(migration, encoding="utf-8")
    (tmp_path / "005_archive.sql").write_text((bootstrap.SQL_DIR / "005_archive.sql").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(bootstrap, "SQL_DIR", tmp_path)

    class MigrationConnection(FakeConnection):
        async def execute(self, sql, *args):
            if sql == library:
                self.tables.update(bootstrap.LIBRARY_TABLES)
            if sql == migration:
                self.tables.add("notifications")
            await super().execute(sql, *args)

    conn = MigrationConnection(bootstrap.CORE_TABLES)

    async def open_pool(name):
        return FakePool(conn)

    monkeypatch.setattr(bootstrap, "open_or_create_database", open_pool)

    async def check():
        for _ in range(2):
            pool, _, _ = await bootstrap.prepare_database()
            await pool.close()
        assert conn.commands.count(migration) == 1
        assert conn.commands.count(library) == 1
        assert conn.tables == bootstrap.REQUIRED_TABLES

    asyncio.run(check())
