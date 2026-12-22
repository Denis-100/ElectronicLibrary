"""One-time, offline demo shelf. Only called under the demo bootstrap lock."""
import json
from pathlib import Path

SHELF = Path(__file__).resolve().parents[1] / "demo" / "chekhov"
MARKER = "chekhov_pdf_v1"


async def seed_reading(conn):
    if await conn.fetchval(
        "SELECT EXISTS(SELECT FROM demo_bootstrap WHERE name=$1)", MARKER
    ):
        return
    entries = json.loads((SHELF / "books.json").read_text(encoding="utf-8"))
    async with conn.transaction():
        await conn.execute("INSERT INTO genres(name) VALUES('Рассказ') ON CONFLICT DO NOTHING")
        for entry in entries:
            # Respect existing editions, including archived or manually edited ones.
            book_id = await conn.fetchval(
                """
                INSERT INTO books(title,author,genre_id,publication_year,description)
                SELECT $1::varchar,'Антон Чехов',id,$2,$3 FROM genres WHERE name='Рассказ'
                  AND NOT EXISTS (
                    SELECT FROM books WHERE title=$1::varchar AND author='Антон Чехов'
                  )
                RETURNING id
                """, entry["title"], entry["year"], entry["description"],
            )
            if book_id is None:
                continue
            stem = SHELF / entry["key"]
            await conn.execute(
                "INSERT INTO book_files(book_id,pdf,cover) VALUES($1,$2,$3)",
                book_id, stem.with_suffix(".pdf").read_bytes(),
                stem.with_suffix(".jpg").read_bytes(),
            )
        await conn.execute("INSERT INTO demo_bootstrap(name) VALUES($1)", MARKER)
