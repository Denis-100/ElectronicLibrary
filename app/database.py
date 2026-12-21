import os
from getpass import getuser
import asyncio
import asyncpg
from dotenv import load_dotenv

load_dotenv()

def connection_settings() -> dict:
    """Use one explicit PostgreSQL target for normal connections and backups."""
    return {
        "host": os.getenv("DB_HOST") or "127.0.0.1",
        "port": int(os.getenv("DB_PORT") or "5432"),
        "user": os.getenv("DB_USER") or getuser(),
        "password": os.getenv("DB_PASSWORD") or None,
        "passfile": os.getenv("LIBRARY_PGPASSFILE") or None,
    }


async def create_pool(database: str | None = None) -> asyncpg.Pool:
    return await asyncpg.create_pool(
        **connection_settings(),
        database=database if database is not None else os.getenv("DB_NAME"),
        min_size=1,
        max_size=10,
    )

async def test_connection():
    pool = await create_pool()

    try:
        async with pool.acquire() as conn:
            result = await conn.fetchval("SELECT 1")
            print(f"Результат запроса: {result}")
    finally:
        await pool.close()

if __name__ == "__main__":
    try:
        asyncio.run(test_connection())
    except Exception as e:
        print(f"Ошибка подключения к бд: {e}")