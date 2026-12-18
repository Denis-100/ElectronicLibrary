"""Подготовка выбранной PostgreSQL при запуске веб-приложения."""

import os
import re
from pathlib import Path

import asyncpg

from app.database import create_pool

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
CORE_TABLES = {
    "users", "genres", "books", "book_copies",
    "reservations", "loans", "action_logs",
}
REQUIRED_TABLES = CORE_TABLES | {"notifications"}
NOTIFICATIONS_MIGRATION = "003_notifications.sql"
DEMO_SEEDS = (
    "seed_demo.sql",
    "seed_demo_users.sql",
    "seed_demo_activity.sql",
)
BOOTSTRAP_LOCK = 2026121801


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


async def prepare_database() -> tuple[asyncpg.Pool, str, str]:
    """Вернуть (pool, mode, database_name), не меняя существующие данные."""
    mode = get_app_mode()
    name = get_target_database(mode)
    pool = await open_or_create_database(name)

    try:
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
            finally:
                await conn.execute(
                    "SELECT pg_advisory_unlock($1::bigint)", BOOTSTRAP_LOCK
                )
    except BaseException:
        await pool.close()
        raise

    return pool, mode, name
