from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from app.database import create_pool


@asynccontextmanager
async def temporary_database():

    database_name = f"library_demo_{uuid4().hex}"

    schema_path = (
        Path(__file__).resolve().parent.parent
        / "sql" / "schema.sql"
    )

    schema = schema_path.read_text(encoding="utf-8")

    admin_pool = await create_pool("postgres")

    try:
        async with admin_pool.acquire() as conn:

            await conn.execute(
                f'CREATE DATABASE "{database_name}"'
            )

            print("Создана временная БД:", database_name)

            try:
                pool = await create_pool(database_name)

                try:
                    async with pool.acquire() as demo_conn:
                        await demo_conn.execute(schema)

                    yield pool

                finally:
                    await pool.close()

            finally:
                await conn.execute(
                    f'DROP DATABASE "{database_name}"'
                )

                print("Временная БД удалена")

    finally:
        await admin_pool.close()