"""КТ18: изолированная PostgreSQL и реальный HTTP API."""
import asyncio
import csv
from io import StringIO

import pytest

from test_kt12 import accounts

PREFIX = "/api/books/import"
HEADER = "title;author;genre;publication_year;copies\n"


async def send(client, raw):
    return await client.post(PREFIX + "/preview", headers={"Content-Type": "text/csv"}, content=raw)


async def approve(client, preview):
    return await client.post(PREFIX + "/confirm", json={"preview_id": preview["preview_id"]})


def test_import_valid_preview_confirmation_replay_and_audit():
    async def scenario():
        async with accounts() as (pool, clients, _ids, _genre):
            staff = clients["librarian"]
            raw = ("\ufeff" + HEADER + "Книга;Автор;Test;2020;2\nКнига;Автор;Test;;1\n").encode()
            response = await send(staff, raw)
            assert response.status_code == 200, response.text
            assert response.headers["cache-control"] == "no-store"
            plan = response.json()
            assert plan["ready_count"] == 2 and not plan["rejected_count"]
            assert await pool.fetchval("SELECT count(*) FROM books") == 0
            done = await approve(staff, plan)
            assert done.status_code == 200, done.text
            assert done.headers["cache-control"] == "no-store"
            assert (done.json()["imported_count"], done.json()["rejected_count"]) == (2, 0)
            assert all(row["status"] == "imported" and row["book_id"] for row in done.json()["rows"])
            assert await pool.fetchval("SELECT count(*) FROM books") == 2
            assert await pool.fetchval("SELECT count(DISTINCT inventory_number) FROM book_copies") == 3
            assert (await approve(staff, plan)).status_code == 409
            repeat = (await send(staff, raw)).json()
            assert repeat["ready_count"] == 0 and repeat["rejected_count"] == 2
            assert await pool.fetchval("SELECT count(*) FROM action_logs WHERE action='import_books' AND result='success'") == 1
    asyncio.run(scenario())


@pytest.mark.parametrize("raw,expected", [
    (b"{}", 400),
    (b"\xFF\xFE", 400),
    (b"title;author;genre;copies\nTitle;Author;Test;1\n", 400),
    ((HEADER + '"invalid;broken\n').encode(), 400),
    (b"x" * (1024 * 1024 + 1), 413),
])
def test_bad_structure_encoding_and_upload_limits(raw, expected):
    async def scenario():
        async with accounts() as (pool, clients, _ids, _genre):
            response = await send(clients["admin"], raw)
            assert response.status_code == expected, response.text
            assert await pool.fetchval("SELECT count(*) FROM books") == 0
    asyncio.run(scenario())


def test_partial_file_missing_fields_business_rules_duplicate_and_safe_report():
    async def scenario():
        async with accounts() as (pool, clients, _ids, _genre):
            staff = clients["librarian"]
            raw = HEADER + (
                '"Первая\nкнига";Автор;TEST;1995;2\n'
                'ПЕРВАЯ   КНИГА;автор;Test;1995;1\n'
                '=Formula;Автор;Unknown;;1\n'
                ';Автор;Test;;1\n'
                'Книга;Автор;Test;50000;1\n'
                'Книга;Автор;Test;;0\n'
            )
            p = (await send(staff, raw.encode())).json()
            assert (p["ready_count"], p["rejected_count"]) == (1, 5)
            assert [r["line"] for r in p["rows"]] == [2, 4, 5, 6, 7, 8]
            assert "Дубликат" in p["rows"][1]["reason"]
            done = (await approve(staff, p)).json()
            assert (done["imported_count"], done["rejected_count"]) == (1, 5)
            for report in (p["report_csv"], done["report_csv"]):
                rows = list(csv.reader(StringIO(report.removeprefix("\ufeff")), delimiter=";"))
                assert [r[0] for r in rows[1:]] == ["4", "5", "6", "7", "8"]
                assert rows[2][1] == "'=Formula"
            assert await pool.fetchval("SELECT count(*) FROM books") == 1
            assert await pool.fetchval("SELECT count(*) FROM book_copies") == 2
    asyncio.run(scenario())


def test_confirm_rechecks_database_and_never_promotes_rejected_rows():
    async def scenario():
        async with accounts() as (pool, clients, _ids, genre):
            staff = clients["librarian"]
            raw = HEADER + "Existing;Writer;Test;;1\nMissing genre;Writer;New genre;;1\nAvailable;Writer;Test;;1\n"
            p = (await send(staff, raw.encode())).json()
            assert (p["ready_count"], p["rejected_count"]) == (2, 1)
            manual = await staff.post("/api/books", json={"title": " existing ", "author": "WRITER", "genre_id": genre, "copies_count": 1})
            assert manual.status_code == 201
            assert (await staff.post(f"/api/books/{manual.json()['id']}/archive")).status_code == 200
            await pool.execute("INSERT INTO genres(name) VALUES('New genre')")
            result = (await approve(staff, p)).json()
            assert [r["status"] for r in result["rows"]] == ["rejected", "rejected", "imported"]
            assert await pool.fetchval("SELECT count(*) FROM books") == 2
            assert await pool.fetchval("SELECT count(*) FROM book_copies") == 2
    asyncio.run(scenario())


def test_concurrent_imports_lock_deduplication_across_two_sessions():
    async def scenario():
        async with accounts() as (pool, clients, _ids, _genre):
            first, second = clients["librarian"], clients["admin"]
            raw = (HEADER + "Concurrent;Author;Test;2020;3\n").encode()
            plan1, plan2 = [(await send(c, raw)).json() for c in (first, second)]
            assert plan1["ready_count"] == plan2["ready_count"] == 1
            outcomes = await asyncio.gather(approve(first, plan1), approve(second, plan2))
            assert all(r.status_code == 200 for r in outcomes)
            assert sorted(r.json()["imported_count"] for r in outcomes) == [0, 1]
            assert await pool.fetchval("SELECT count(*) FROM books") == 1
            assert await pool.fetchval("SELECT count(*) FROM book_copies") == 3
    asyncio.run(scenario())


def test_import_route_access_and_session_binding():
    async def scenario():
        async with accounts() as (pool, clients, _ids, _genre):
            raw = (HEADER + "Registered;Author;Test;;1\n").encode()
            staff = clients["librarian"]
            response = await staff.get(PREFIX + "/template")
            assert response.status_code == 200 and "attachment;" in response.headers["content-disposition"]
            assert response.content.decode("utf-8-sig").strip() == HEADER.strip()
            old_plan = (await send(staff, raw)).json()
            for role, status in (("reader", 403), ("guest", 401)):
                client = clients[role]
                assert (await send(client, raw)).status_code == status
                assert (await approve(client, old_plan)).status_code == status
                assert (await client.get(PREFIX + "/template")).status_code == status
            assert (await approve(clients["admin"], old_plan)).status_code == 409
            assert (await staff.post("/api/auth/logout")).status_code == 200
            assert (await staff.post("/api/auth/login", json={"email": "librarian@example.com", "password": "TestPassword123"})).status_code == 200
            assert (await approve(staff, old_plan)).status_code == 409
            assert await pool.fetchval("SELECT count(*) FROM books") == 0
    asyncio.run(scenario())
