"""Архив фонда. Каждый сценарий выполняется в отдельной БД."""
import asyncio

from test_kt12 import accounts
from test_kt19 import book, bulk
from test_kt20 import backup_config, web, cleanup, login, add_book

ARCHIVE = "/api/library/archive"


def scenario(fn):
    async def run():
        async with accounts() as (pool, clients, ids, genre):
            staff = clients["librarian"]
            num = await book(staff, genre, "Архив")
            await fn(pool, clients, ids, genre, staff, num)

    def test():
        asyncio.run(run())
    test.__name__ = fn.__name__
    return test


def archive(client, num):
    return client.post(f"/api/books/{num}/archive")


def restore(client, num):
    return client.post(f"/api/library/restore/{num}")


@scenario
async def test_archive_date_and_actor(pool, clients, ids, genre, staff, num):
    assert (await archive(staff, num)).is_success
    row, = (await staff.get(ARCHIVE)).json()
    assert row["archived_at"] and row["archived_by"] and row["id"] == num
    assert (await clients["reader"].get("/api/books")).json() == []


@scenario
async def test_restore_clears_date(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    assert (await restore(clients["admin"], num)).is_success
    assert await pool.fetchval("SELECT is_active AND archived_at IS NULL FROM books WHERE id=$1", num)
    assert (await restore(staff, num)).status_code == 409


@scenario
async def test_reservation_blocks_archive(pool, clients, ids, genre, staff, num):
    assert (await clients["reader"].post(f"/api/books/{num}/reserve")).is_success
    assert (await archive(staff, num)).status_code == 400
    assert await pool.fetchval("SELECT is_active AND archived_at IS NULL FROM books WHERE id=$1", num)


@scenario
async def test_repeated_archive_keeps_timestamp(pool, clients, ids, genre, staff, num):
    assert (await bulk(staff, "archive", [num])).is_success
    row, = (await staff.get(ARCHIVE)).json()
    assert row["archived_at"]
    assert (await archive(staff, num)).status_code == 400
    assert (await staff.get(ARCHIVE)).json() == [row]


@scenario
async def test_duplicate_and_audit(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    await book(staff, genre, "  АРХИВ ")
    assert (await restore(staff, num)).status_code == 409
    assert await pool.fetchval("SELECT NOT is_active FROM books WHERE id=$1", num)
    event, = (await staff.get("/api/logs?action=restore_book")).json()
    assert event["entity_id"] == num and event["result"] == "failure"
    assert event["user_id"] == ids["librarian"] and event["details"]


@scenario
async def test_history_and_reports(pool, clients, ids, genre, staff, num):
    copy = await pool.fetchval("SELECT id FROM book_copies WHERE book_id=$1", num)
    loan = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy})
    assert loan.is_success
    assert (await archive(staff, num)).status_code == 400
    assert (await staff.post("/api/loans/%s/return" % loan.json()["id"])).is_success
    url = "/api/analytics/export?start_date=2020-01-01&end_date=2099-12-31"
    report = await staff.get(url)
    assert report.is_success and "Архив" in report.text
    for change in (archive, restore):
        assert (await change(staff, num)).is_success
        assert (await staff.get(url)).content == report.content
        assert await pool.fetchval("SELECT count(*) FROM loans WHERE copy_id=$1", copy) == 1


@scenario
async def test_permissions(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    for role, status in (("reader", 403), ("guest", 401)):
        client = clients[role]
        assert (await client.get(ARCHIVE)).status_code == status
        assert (await client.get(ARCHIVE + "/export")).status_code == status
        assert (await restore(client, num)).status_code == status
        assert (await archive(client, num)).status_code == status
    assert await pool.fetchval(
        "SELECT count(*) FROM action_logs WHERE entity_id=$1 AND user_id=$2 "
        "AND action IN ('archive_book','restore_book') AND result='failure'", num, ids["reader"]
    ) == 2


@scenario
async def test_archived_excluded(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    reader = clients["reader"]
    assert (await reader.post(f"/api/books/{num}/reserve")).status_code == 400
    assert (await reader.put(f"/api/library/favorites/{num}?value=true")).status_code == 404
    assert "Архив" not in (await reader.get("/api/books/export")).text


@scenario
async def test_filtered_archive_csv(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    await archive(staff, await book(staff, genre, "Другая"))
    result = await staff.get(ARCHIVE + "/export", params={"query": "АРХ", "genre_id": genre})
    assert result.is_success and "Архив" in result.text and "Другая" not in result.text


@scenario
async def test_parallel_restore(pool, clients, ids, genre, staff, num):
    await archive(staff, num)
    responses = await asyncio.gather(restore(staff, num), restore(clients["admin"], num))
    assert sorted(r.status_code for r in responses) == [200, 409]


def test_restart_and_migration(backup_config):
    async def run():
        name, _ = backup_config
        try:
            async with web() as (admin, _, guest):
                await login(admin)
                num = await add_book(admin, "До обновления")
                assert (await archive(admin, num)).is_success
                row, = (await admin.get(ARCHIVE)).json()
                from app.main import app
                # Simulate the previous schema only inside this disposable test DB.
                await app.state.pool.execute("ALTER TABLE books DROP COLUMN archived_at")
            for _ in range(2):
                async with web() as (admin, _, guest):
                    await login(admin)
                    assert (await admin.get(ARCHIVE)).json() == [row]
                    assert (await guest.get("/api/books")).json() == []
        finally:
            await cleanup(name)
    asyncio.run(run())
