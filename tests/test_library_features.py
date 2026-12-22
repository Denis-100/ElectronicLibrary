import asyncio
from io import BytesIO

from pypdf import PdfWriter
from PIL import Image

from test_kt12 import accounts

BASE = "/api/library/"


async def create(staff, genre):
    book = await staff.post(
        "/api/books",
        json={"title": "Ёжик", "author": "Лев", "genre_id": genre, "copies_count": 2},
    )
    assert book.status_code == 201
    return str(book.json()["id"])


def test_digital_shelf():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            s, r, g, o = (clients[k] for k in ("librarian", "reader", "guest", "other"))
            b = await create(s, genre)
            pdf = BASE + "files/" + b + "/pdf"
            assert (await s.put(pdf, content=b"bad")).status_code == 400
            stream = BytesIO()
            doc = PdfWriter()
            doc.add_blank_page(150, 150)
            doc.write(stream)
            assert (await r.put(pdf, content=stream.getvalue())).status_code == 403
            assert (await s.put(pdf, content=stream.getvalue())).is_success
            assert (await g.get(pdf)).status_code == 401
            assert (await r.get(pdf)).content == stream.getvalue()
            cover = BASE + "files/" + b + "/cover"
            data = BytesIO()
            Image.new("RGB", (64, 64)).save(data, "PNG")
            assert (await s.put(cover, content=data.getvalue())).is_success
            assert (await g.get(cover)).headers["content-type"] == "image/jpeg"
            assert (await r.put(BASE + "favorites/" + b + "?value=true")).is_success
            reviews = BASE + "reviews/" + b
            for rating in [3, 5]:
                assert (
                    await r.put(reviews, json={"rating": rating, "review": "Отлично"})
                ).is_success
            assert len((await o.get(reviews)).json()) == 1
            assert (await r.get(BASE + "summary")).json()[0]["favorite"]
            assert not (await o.get(BASE + "summary")).json()[0]["favorite"]
            assert (await r.put(reviews, json={})).is_success
            assert not (await r.get(reviews)).json()
            assert (await s.post("/api/books/" + b + "/archive")).is_success
            assert (await r.get(pdf)).status_code == 404
            assert (await s.post(BASE + "restore/" + b)).is_success
            assert (await r.get(pdf)).content == stream.getvalue()
            assert (await s.delete(pdf)).is_success
            assert (await r.get(pdf)).status_code == 404

    asyncio.run(scenario())


def test_swap_renew_inventory():
    async def scenario():
        async with accounts() as (pool, c, ids, genre):
            s, r = c["librarian"], c["reader"]
            b = await create(s, genre)
            assert (await s.get("/api/books", params={"query": "ёжИК"})).json()
            inv = BASE + "inventory/" + b
            copies = (await s.get(inv)).json()
            first, second = [x["id"] for x in copies]
            reserve = (await r.post("/api/books/" + b + "/reserve")).json()
            assert (await s.put(f"{inv}/{first}?value=false")).status_code == 409
            data = {"copy_id": second, "user_id": ids["reader"]}
            assert (await s.post("/api/loans", json=data)).status_code == 400
            data["replace_reservation"] = reserve["id"]
            loan = (await s.post("/api/loans", json=data)).json()["id"]
            assert (await r.get("/api/me/reservations")).json()[0][
                "status"
            ] == "completed"
            assert (await s.put(f"{inv}/{first}?value=false")).is_success
            assert (await s.put(f"{inv}/{first}?value=true")).is_success
            assert (await s.put(f"{inv}/{second}?value=false")).status_code == 409
            renew = BASE + "renew/" + str(loan)
            assert (await c["other"].post(renew)).status_code == 409
            await pool.execute(
                "UPDATE loans SET due_date=current_date+1 WHERE id=$1", loan
            )
            for _ in range(2):
                items = (await r.get("/api/me/notifications")).json()["items"]
                assert sum(x["kind"] == "due_soon" for x in items) == 1
            assert (await r.post(renew)).is_success
            assert (await r.post(renew)).status_code == 409
            assert (await s.post(f"/api/loans/{loan}/return")).is_success

    asyncio.run(scenario())


def test_genres():
    async def scenario():
        async with accounts() as (pool, c, ids, genre):
            url = BASE + "genres/"
            a = c["admin"]
            assert (
                await c["librarian"].put(url + "0", json={"name": "Лирика"})
            ).status_code == 403
            assert (await a.put(url + "0", json={"name": "Лирика"})).is_success
            num = str(await pool.fetchval("SELECT id FROM genres WHERE name='Лирика'"))
            assert (await a.put(url + num, json={"name": "Стихи"})).is_success
            assert (await a.delete(url + num)).is_success
            await create(a, genre)
            assert (await a.delete(url + str(genre))).status_code == 409

    asyncio.run(scenario())


def test_create_with_files_and_private_csv():
    import json

    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            staff, reader = clients["librarian"], clients["reader"]
            url = "/api/books/with-files"
            fields = {"title": "Сборник", "author": "Автор", "genre_id": genre, "copies_count": 0}
            data = {"metadata": json.dumps(fields), "description": "Рассказы"}
            files = {"pdf": ("test.pdf", b"broken")}
            assert (await reader.post(url, data=data, files=files)).status_code == 403
            assert (await staff.post(url, data=data, files=files)).status_code == 400
            assert not await pool.fetchval("SELECT id FROM books WHERE title='Сборник'")
            pdf, cover = BytesIO(), BytesIO()
            doc = PdfWriter()
            doc.add_blank_page(150, 150)
            doc.write(pdf)
            Image.new("RGB", (64, 64)).save(cover, "PNG")
            files = {"pdf": ("a.pdf", pdf.getvalue()), "cover": ("a.png", cover.getvalue())}
            result = await staff.post(url, data=data, files=files)
            assert result.status_code == 201, result.text
            book = str(result.json()["id"])
            assert result.json()["description"] == "Рассказы"
            assert (await reader.get(BASE + "files/" + book + "/pdf")).content == pdf.getvalue()
            assert (await reader.get(BASE + "files/" + book + "/cover")).is_success
            assert not (await staff.get(BASE + "inventory/" + book)).json()
            assert (await reader.put(BASE + "favorites/" + book + "?value=true")).is_success
            export = "/api/books/export?favorites=true&pdf_only=true"
            assert "Сборник" in (await reader.get(export)).text
            assert "Сборник" not in (await clients["other"].get(export)).text
            assert (await clients["guest"].get(export)).status_code == 401

    asyncio.run(scenario())


def test_favorite_audit_tracks_only_changes():
    async def scenario():
        async with accounts() as (pool, clients, ids, genre):
            book = await create(clients["librarian"], genre)
            reader = clients["reader"]
            url = BASE + "favorites/" + book + "?value="
            assert (await clients["guest"].put(url + "true")).status_code == 401
            assert (await clients["librarian"].put(url + "true")).status_code == 403
            assert (await reader.put(url + "false")).is_success
            for value in ("true", "false"):
                results = await asyncio.gather(reader.put(url + value), reader.put(url + value))
                assert all(r.is_success for r in results)
            rows = await pool.fetch(
                """SELECT action, user_id, old_values->>'favorite', new_values->>'favorite'
                   FROM action_logs WHERE entity_type='book' AND entity_id=$1
                   AND action IN ('add_favorite','remove_favorite') AND result='success'
                   ORDER BY id""", int(book),
            )
            actor = (await reader.get("/api/auth/me")).json()["id"]
            assert list(map(tuple, rows)) == [
                ("add_favorite", actor, "false", "true"),
                ("remove_favorite", actor, "true", "false"),
            ]

            for action, value in (("add_favorite", True), ("remove_favorite", False)):
                response = await clients["librarian"].get(
                    "/api/logs", params={"action": action, "user_id": actor}
                )
                assert response.is_success
                event, = response.json()
                assert event["action"] == action
                assert event["new_values"] == {"favorite": value}
                assert event["old_values"] == {"favorite": not value}

    asyncio.run(scenario())
