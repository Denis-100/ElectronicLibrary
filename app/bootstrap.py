"""Подготовка выбранной PostgreSQL при запуске веб-приложения."""

import asyncio
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg

from app.database import create_pool
from app.demo_reading import seed_reading
from app.modules.users import hasher, validate_email, validate_full_name
from app.modules.action_logs import record_action

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
CORE_TABLES = {
    "users", "genres", "books", "book_copies",
    "reservations", "loans", "action_logs",
}
LIBRARY_TABLES = {"reader_books", "book_files"}
REQUIRED_TABLES = CORE_TABLES | {"notifications"} | LIBRARY_TABLES
NOTIFICATIONS_MIGRATION = "003_notifications.sql"
DEMO_SEEDS = (
    "seed_demo.sql",
    "seed_demo_users.sql",
    "seed_demo_activity.sql",
)
BOOTSTRAP_LOCK = 2026121801
RELEASE_GENRES = ("Детектив", "Приключения", "Программирование", "Роман", "Фантастика", "Фэнтези")



def get_app_mode() -> str:
    mode = os.getenv("APP_MODE", "release").strip().lower()

    if mode not in ("demo", "release"):
        raise RuntimeError("APP_MODE должен быть 'demo' или 'release'")

    return mode


def get_target_database(mode: str) -> str:
    base_name = os.getenv("DB_NAME", "").strip()

    # Идентификаторы нельзя передать в SQL параметром: ограничиваем алфавит.
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", base_name):
        raise RuntimeError("DB_NAME должен содержать только латинские буквы, цифры и '_'")

    if base_name.lower() in ("postgres", "template0", "template1"):
        raise RuntimeError("DB_NAME не должен указывать на служебную базу PostgreSQL")

    name = f"{base_name}_demo" if mode == "demo" else base_name

    if len(name.encode("utf-8")) > 63:
        raise RuntimeError("Имя базы PostgreSQL превышает 63 байта")

    if mode == "demo":
        host = os.getenv("DB_HOST", "localhost").strip().lower()
        if host not in ("localhost", "127.0.0.1", "::1", ""):
            raise RuntimeError("APP_MODE=demo разрешён только с локальной PostgreSQL")

    return name


async def open_or_create_database(name: str) -> asyncpg.Pool:
    """Проверить наличие БД до подключения к ней и создать при отсутствии."""
    try:
        maintenance_pool = await create_pool("postgres")
    except asyncpg.InsufficientPrivilegeError:
        # Уже созданная БД может быть доступна без CONNECT к postgres.
        return await create_pool(name)

    try:
        async with maintenance_pool.acquire() as conn:
            exists = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pg_database WHERE datname = $1)",
                name
            )
            if not exists:
                try:
                    # CREATE DATABASE выполняется вне транзакции.
                    await conn.execute(f'CREATE DATABASE "{name}"')
                except asyncpg.DuplicateDatabaseError:
                    # Параллельный запуск уже успел создать БД.
                    pass
                except asyncpg.InsufficientPrivilegeError as exc:
                    raise RuntimeError(
                        f"Не удалось создать БД '{name}': пользователь PostgreSQL "
                        "должен иметь право CREATEDB."
                    ) from exc
    finally:
        await maintenance_pool.close()

    return await create_pool(name)


async def prepare_release_defaults(conn) -> None:
    """Only trusted host configuration can initialize the first release admin."""
    async with conn.transaction():
        await conn.execute(
            "INSERT INTO genres (name) SELECT candidate.name FROM unnest($1::text[]) candidate(name) "
            "WHERE NOT EXISTS (SELECT 1 FROM action_logs WHERE action='manage_genre') "
            "AND NOT EXISTS (SELECT 1 FROM genres WHERE genres.name=candidate.name) "
            "ON CONFLICT (name) DO NOTHING",
            RELEASE_GENRES,
        )
        if await conn.fetchval("SELECT EXISTS(SELECT 1 FROM users WHERE role = 'admin')"):
            return
        email = os.getenv("INITIAL_ADMIN_EMAIL", "").strip()
        password = os.getenv("INITIAL_ADMIN_PASSWORD", "")
        if not email or not password:
            raise RuntimeError(
                "Для первого запуска release задайте INITIAL_ADMIN_EMAIL и "
                "INITIAL_ADMIN_PASSWORD в локальном .env."
            )
        try:
            email = validate_email(email)
            name = validate_full_name(os.getenv("INITIAL_ADMIN_NAME", "Администратор"))
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
        if not 12 <= len(password) <= 128 or not password.strip():
            raise RuntimeError("INITIAL_ADMIN_PASSWORD: нужен уникальный пароль длиной 12–128 символов")
        password_hash = await asyncio.to_thread(hasher.hash, password)
        admin_id = await conn.fetchval(
            "INSERT INTO users (full_name, email, password_hash, role) "
            "VALUES ($1, $2, $3, 'admin') ON CONFLICT (email) DO NOTHING RETURNING id",
            name, email, password_hash,
        )
        if admin_id is None:
            raise RuntimeError("INITIAL_ADMIN_EMAIL уже занят: укажите свободный адрес")
        await record_action(
            conn, action="initialize_admin", entity_type="user",
            entity_id=admin_id, user_id=admin_id,
        )


async def _prepare_schema(pool, mode: str, name: str) -> None:
    async with pool.acquire() as conn:
        # Защита при запуске нескольких процессов одновременно.
        await conn.execute("SELECT pg_advisory_lock($1::bigint)", BOOTSTRAP_LOCK)
        try:
            rows = await conn.fetch(
                "SELECT tablename FROM pg_catalog.pg_tables "
                "WHERE schemaname = current_schema()"
            )
            existing_tables = {row["tablename"] for row in rows}

            if not existing_tables:
                await conn.execute(
                    (SQL_DIR / "schema.sql").read_text(encoding="utf-8")
                )
            elif not CORE_TABLES.issubset(existing_tables):
                missing = ", ".join(sorted(CORE_TABLES - existing_tables))
                raise RuntimeError(
                    f"БД '{name}' уже существует, но схема неполная "
                    f"(нет: {missing}). Проверьте SQL-миграции вручную: "
                    "существующие данные не изменены."
                )

            elif "notifications" not in existing_tables:
                await conn.execute(
                    (SQL_DIR / NOTIFICATIONS_MIGRATION).read_text(encoding="utf-8")
                )

            if existing_tables and not LIBRARY_TABLES.issubset(existing_tables):
                await conn.execute((SQL_DIR / "004_library.sql").read_text(encoding="utf-8"))

            if existing_tables and not await conn.fetchval(
                "SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid='books'::regclass "
                "AND attname='archived_at' AND NOT attisdropped)"
            ):
                await conn.execute((SQL_DIR / "005_archive.sql").read_text(encoding="utf-8"))

            if mode == "demo":
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS demo_bootstrap ("
                    "name TEXT PRIMARY KEY, "
                    "applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
                seeded = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM demo_bootstrap "
                    "WHERE name = 'initial_data_v1')"
                )
                if not seeded:
                    for filename in DEMO_SEEDS:
                        await conn.execute(
                            (SQL_DIR / filename).read_text(encoding="utf-8")
                        )
                    await conn.execute(
                        "INSERT INTO demo_bootstrap (name) "
                        "VALUES ('initial_data_v1')"
                    )
                await seed_reading(conn)
            else:
                await prepare_release_defaults(conn)
        finally:
            await conn.execute(
                "SELECT pg_advisory_unlock($1::bigint)", BOOTSTRAP_LOCK
            )


async def prepare_database() -> tuple[asyncpg.Pool, str, str]:
    """Prepare a pool for scripts and database checks."""
    mode = get_app_mode()
    name = get_target_database(mode)
    pool = await open_or_create_database(name)
    try:
        await _prepare_schema(pool, mode, name)
    except BaseException:
        await pool.close()
        raise
    return pool, mode, name


@asynccontextmanager
async def application_database(on_guard_loss=None, before_schema=None):
    """Keep a database-specific instance guard for the web process lifetime."""
    mode = get_app_mode()
    name = get_target_database(mode)
    pool = await open_or_create_database(name)
    try:
        async with pool.acquire() as guard:
            locked = await guard.fetchval("SELECT pg_try_advisory_lock(1280197202, 20)")
            if not locked:
                raise RuntimeError(f"База '{name}' уже обслуживается другим процессом приложения.")
            if on_guard_loss is not None:
                guard.add_termination_listener(on_guard_loss)
            try:
                # Revalidate durable restore state while holding the same
                # lease that excludes a competing web process.
                if before_schema is not None:
                    await before_schema(guard)
                # A second web server may not initialize schema or serve writes.
                await _prepare_schema(pool, mode, name)
                yield pool, mode, name
            finally:
                if not guard.is_closed():
                    await guard.execute("SELECT pg_advisory_unlock(1280197202, 20)")
    finally:
        await pool.close()
