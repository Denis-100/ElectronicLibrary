import os
import asyncio
import asyncpg
from dotenv import load_dotenv

load_dotenv()

async def create_pool(
    database: str | None = None
) -> asyncpg.Pool:

    return await asyncpg.create_pool(
        host=os.getenv("DB_HOST"),
        port=int(os.getenv("DB_PORT", "5432")),
        database=database if database is not None else os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        min_size=1,
        max_size=10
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