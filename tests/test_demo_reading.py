import asyncio
from io import BytesIO

from PIL import Image
from pypdf import PdfReader

from app.demo_reading import seed_reading
from app.modules.catalog import search_books
from app.test_database import temporary_database


def test_demo_library_is_offline_and_seeded_once():
    async def scenario():
        async with temporary_database() as pool:
            async with pool.acquire() as conn:
                await conn.execute("CREATE TABLE demo_bootstrap(name TEXT PRIMARY KEY)")
                assert not await conn.fetchval("SELECT count(*) FROM books")
                await seed_reading(conn)
                files = await conn.fetch(
                    "SELECT title, pdf, cover FROM books JOIN book_files ON books.id=book_id"
                )
                assert len(files) == 15
                for row in files:
                    pdf = PdfReader(BytesIO(row["pdf"]))
                    assert pdf.metadata.title == row["title"]
                    assert len(pdf.pages) >= 3
                    assert len(pdf.pages[1].extract_text()) > 100
                    Image.open(BytesIO(row["cover"])).verify()
                await conn.execute("UPDATE books SET description='Правка читателя'")
                await seed_reading(conn)
                assert await conn.fetchval("SELECT count(*) FROM books") == 15
                assert await conn.fetchval("SELECT count(*) FROM books WHERE description='Правка читателя'") == 15
            assert len(await search_books(pool, pdf_only=True)) == 15

    asyncio.run(scenario())
