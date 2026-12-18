"""КТ14: личные уведомления и атомарность, на временной PostgreSQL."""
import asyncio

import pytest

from app.modules import loans, reservations
from app.modules.catalog import add_copy
from test_kt12 import accounts


INBOX = "/api/me/notifications"


async def book_with_copy(pool, staff, genre, name, inventory):
    response = await staff.post("/api/books", json={
        "title": name, "author": "Тестовый автор", "genre_id": genre,
    })
    assert response.status_code == 201
    book_id = response.json()["id"]
    copy = await add_copy(pool, book_id, inventory)
    return book_id, copy.id


def test_notifications_follow_the_owner_and_read_status_is_idempotent():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            guest, reader, other, staff, admin = (
                clients[key] for key in ("guest", "reader", "other", "librarian", "admin")
            )
            assert (await guest.get(INBOX)).status_code == 401
            assert (await guest.patch(INBOX + "/read-all")).status_code == 401
            assert (await reader.get(INBOX)).json() == {
                "items": [], "unread_count": 0, "next_before_id": None,
            }
            assert (await reader.get(INBOX, params={"limit": 51})).status_code == 422
            book_id, copy_id = await book_with_copy(pool, staff, genre, "Новая книга", "KT14-01")
            other_book, _ = await book_with_copy(pool, staff, genre, "Другая книга", "KT14-02")

            response = await reader.post(f"/api/books/{book_id}/reserve")
            assert response.status_code == 201
            reservation = response.json()
            assert (await reader.post(f"/api/books/{book_id}/reserve")).status_code == 400
            assert (await other.post(f"/api/books/{other_book}/reserve")).status_code == 201
            response = await staff.post("/api/loans", json={"user_id": ids["reader"], "copy_id": copy_id})
            assert response.status_code == 201
            loan = response.json()
            returned = f"/api/loans/{loan['id']}/return"
            assert (await staff.post(returned)).status_code == 200
            assert (await staff.post(returned)).status_code == 400

            response = await reader.get(INBOX, params={"limit": 2})
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            first = response.json()
            assert first["unread_count"] == 3
            assert [(r["kind"], r["entity_id"]) for r in first["items"]] == [
                ("loan_returned", loan["id"]), ("loan_issued", loan["id"]),
            ]
            assert first["next_before_id"] == first["items"][-1]["id"]
            second = (await reader.get(INBOX, params={"before_id": first["next_before_id"]})).json()
            assert second["next_before_id"] is None
            assert second["unread_count"] == 3
            assert [(r["kind"], r["entity_id"]) for r in second["items"]] == [
                ("reservation_created", reservation["id"]),
            ]
            assert all(
                row["book_title"] == "Новая книга" and row["created_at"] and row["read_at"] is None
                for row in first["items"] + second["items"]
            )

            did = first["items"][0]["id"]
            address = INBOX + f"/{did}/read"
            assert (await other.patch(address)).status_code == 404
            assert (await admin.patch(address)).status_code == 404
            assert (await staff.get(INBOX)).json()["items"] == []
            assert (await reader.patch(address)).json() == {"unread_count": 2}
            time = (await reader.get(INBOX)).json()["items"][0]["read_at"]
            assert time and (await reader.patch(address)).json() == {"unread_count": 2}
            assert (await reader.get(INBOX)).json()["items"][0]["read_at"] == time
            assert (await reader.patch(INBOX + "/read-all")).json() == {"unread_count": 0}
            assert (await reader.patch(INBOX + "/read-all")).json() == {"unread_count": 0}
            assert all(row["read_at"] for row in (await reader.get(INBOX)).json()["items"])
            assert (await other.get(INBOX)).json()["unread_count"] == 1
            assert await pool.fetchval("SELECT COUNT(*) FROM notifications") == 4

    asyncio.run(scenario())


def test_notification_failures_roll_back_each_matching_business_event(monkeypatch):
    async def fail(*args):
        raise RuntimeError("controlled notification persistence failure")

    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            book_id, copy_id = await book_with_copy(
                pool, clients["librarian"], genre, "Книга для атомарности", "KT14-03"
            )
            reader, staff = ids["reader"], ids["librarian"]
            with monkeypatch.context() as patch:
                patch.setattr(reservations, "add_notification", fail)
                with pytest.raises(RuntimeError, match="persistence failure"):
                    await reservations.reserve_book(pool, reader, book_id)
            assert await pool.fetchval("SELECT COUNT(*) FROM reservations") == 0
            assert await pool.fetchval("SELECT COUNT(*) FROM action_logs WHERE action='reserve_book'") == 0
            reserved = await reservations.reserve_book(pool, reader, book_id)

            with monkeypatch.context() as patch:
                patch.setattr(loans, "add_notification", fail)
                with pytest.raises(RuntimeError, match="persistence failure"):
                    await loans.issue_book(pool, reader, copy_id, staff)
            assert await pool.fetchval("SELECT COUNT(*) FROM loans") == 0
            assert await pool.fetchval("SELECT status FROM reservations WHERE id=$1", reserved.id) == "active"
            assert await pool.fetchval("SELECT COUNT(*) FROM action_logs WHERE action='issue_book'") == 0
            issued = await loans.issue_book(pool, reader, copy_id, staff)

            with monkeypatch.context() as patch:
                patch.setattr(loans, "add_notification", fail)
                with pytest.raises(RuntimeError, match="persistence failure"):
                    await loans.return_book(pool, issued.id, staff)
            assert await pool.fetchval("SELECT returned_at FROM loans WHERE id=$1", issued.id) is None
            assert await pool.fetchval("SELECT COUNT(*) FROM action_logs WHERE action='return_book'") == 0
            assert await pool.fetchval("SELECT COUNT(*) FROM notifications") == 2

    asyncio.run(scenario())
