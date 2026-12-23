"""Operations for the catalogue, physical collection and reader's shelf."""

import asyncio
from io import BytesIO
from typing import Annotated, Literal

import asyncpg
from fastapi import APIRouter, HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from pypdf import PdfReader

from app.modules.book_import import key
from app.modules.catalog import lock_book_identity_writes, lock_catalogue_book, check_circulation
from app.modules.export import create_csv, export_filename
from app.modules.action_logs import record_action
from app.modules.availability import is_copy_occupied
from app.modules.notifications import add_notification
from app.routes.auth import (
    get_current_user,
    require_reader,
    require_staff,
    require_archive_staff,
    require_admin,
)

Id = Annotated[int, Field(gt=0, le=2147483647)]
router = APIRouter(prefix="/api/library")


async def active(conn, book_id):
    if not await conn.fetchval(
        "SELECT id FROM books WHERE id=$1 AND is_active FOR UPDATE", book_id
    ):
        raise HTTPException(404, "Книга недоступна")


@router.get("/summary")
async def summary(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    uid = None
    if request.cookies.get("session"):
        try:
            uid = (await get_current_user(request)).id
        except HTTPException as error:
            if error.status_code != 401:
                raise
    return [
        dict(row)
        for row in await request.app.state.pool.fetch(
            """
        WITH stock AS (
          SELECT c.book_id,count(*) AS free FROM book_copies c
          WHERE c.is_active AND NOT EXISTS(SELECT FROM loans WHERE copy_id=c.id AND returned_at IS NULL)
          AND NOT EXISTS(SELECT FROM reservations WHERE copy_id=c.id AND status='active' AND expires_at>now())
          GROUP BY c.book_id
        ), scores AS (
          SELECT book_id,round(avg(rating),1) AS score,count(rating) AS votes,
                 bool_or(user_id=$1 AND favorite) AS favorite FROM reader_books GROUP BY book_id
        )
        SELECT b.id,coalesce(s.free,0) AS available_count, f.cover IS NOT NULL AS cover,
               f.pdf IS NOT NULL AS pdf, v.favorite,v.score,v.votes
        FROM books b LEFT JOIN stock s ON s.book_id=b.id LEFT JOIN scores v ON v.book_id=b.id
        LEFT JOIN book_files f ON f.book_id=b.id WHERE b.is_active
    """,
            uid,
        )
    ]


@router.get("/reviews/{book_id}")
async def reviews(request: Request, book_id: Id):
    return [
        dict(r)
        for r in await request.app.state.pool.fetch(
            """
        SELECT r.user_id,r.rating,r.review,split_part(u.full_name,' ',1) AS author
        FROM reader_books r JOIN users u ON u.id=r.user_id JOIN books b ON b.id=r.book_id
        WHERE r.book_id=$1 AND r.rating IS NOT NULL AND b.is_active ORDER BY r.user_id DESC
    """,
            book_id,
        )
    ]


class Opinion(BaseModel):
    rating: int | None = Field(None, ge=1, le=5, strict=True)
    review: str = Field("", max_length=1500)


@router.put("/reviews/{book_id}")
async def review(request: Request, book_id: Id, data: Opinion):
    user = await require_reader(request)
    async with request.app.state.pool.acquire() as c, c.transaction():
        await active(c, book_id)
        await c.execute(
            """INSERT INTO reader_books(user_id,book_id,rating,review) VALUES($1,$2,$3,$4)
              ON CONFLICT(user_id,book_id) DO UPDATE SET rating=$3,review=$4""",
            user.id,
            book_id,
            data.rating,
            data.review.strip() if data.rating else None,
        )
        await record_action(
            c, "review" if data.rating else "remove_review", "book", book_id, user.id
        )


@router.put("/favorites/{book_id}")
async def favorite(request: Request, book_id: Id, value: bool):
    user = await require_reader(request)
    async with request.app.state.pool.acquire() as c, c.transaction():
        await active(c, book_id)
        # active() locks the book until commit, including concurrent toggles.
        previous = await c.fetchval(
            "SELECT favorite FROM reader_books WHERE user_id=$1 AND book_id=$2",
            user.id, book_id,
        )
        if bool(previous) == value:
            return
        await c.execute(
            """INSERT INTO reader_books(user_id,book_id,favorite) VALUES($1,$2,$3)
              ON CONFLICT(user_id,book_id) DO UPDATE SET favorite=$3""",
            user.id,
            book_id,
            value,
        )
        await record_action(
            c, "add_favorite" if value else "remove_favorite", "book", book_id, user.id,
            old_values={"favorite": bool(previous)}, new_values={"favorite": value},
        )


def validate_file(kind, raw):
    try:
        if kind == "pdf":
            if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-1024:]:
                raise ValueError
            doc = PdfReader(BytesIO(raw))
            if doc.is_encrypted or not len(doc.pages):
                raise ValueError
            return raw
        with Image.open(BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as img:
            if img.width * img.height > 20000000:
                raise ValueError
            img.thumbnail((800, 1200))
            out = BytesIO()
            ImageOps.exif_transpose(img).convert("RGB").save(out, "JPEG", quality=88)
            return out.getvalue()
    except Exception as exc:
        raise HTTPException(
            400, "Нужен корректный PDF без пароля или обложка JPG, PNG, WebP до 20 Мп"
        ) from exc


FileKind = Literal["pdf", "cover"]


@router.get("/files/{book_id}/{kind}")
async def read_file(request: Request, book_id: Id, kind: FileKind):
    if kind == "pdf":
        await get_current_user(request)
    data = await request.app.state.pool.fetchval(
        f"SELECT f.{kind} FROM book_files f JOIN books b ON b.id=f.book_id WHERE b.is_active AND b.id=$1",
        book_id,
    )
    if not data:
        raise HTTPException(404, "Файл недоступен")
    return Response(
        data,
        media_type="application/pdf" if kind == "pdf" else "image/jpeg",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )


@router.api_route("/files/{book_id}/{kind}", methods=["PUT", "DELETE"])
async def change_file(request: Request, book_id: Id, kind: FileKind):
    user = await require_staff(request)
    data = None
    if request.method == "PUT":
        limit = 25 if kind == "pdf" else 5
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > limit * 1024**2:
                raise HTTPException(413, f"Файл больше {limit} МБ")
            raw.extend(part)
        data = await asyncio.to_thread(validate_file, kind, bytes(raw))
    async with request.app.state.pool.acquire() as c, c.transaction():
        await active(c, book_id)
        await c.execute(
            f"""INSERT INTO book_files(book_id,{kind}) VALUES($1,$2)
                        ON CONFLICT(book_id) DO UPDATE SET {kind}=$2""",
            book_id,
            data,
        )
        await record_action(
            c, ("upload_" if data else "delete_") + kind, "book", book_id, user.id
        )


class Description(BaseModel):
    text: str = Field(max_length=4000)


@router.put("/description/{book_id}")
async def describe(request: Request, book_id: Id, data: Description):
    user = await require_staff(request)
    async with request.app.state.pool.acquire() as c, c.transaction():
        await active(c, book_id)
        await c.execute(
            "UPDATE books SET description=$2 WHERE id=$1", book_id, data.text.strip()
        )
        await record_action(c, "description", "book", book_id, user.id)


async def archive_rows(pool):
    return await pool.fetch("""
        SELECT b.id,b.title,b.author,b.publication_year,b.genre_id,b.description,
               b.archived_at,g.name AS genre,u.full_name AS archived_by,
               f.pdf IS NOT NULL AS pdf,
               (SELECT count(*) FROM book_copies bc WHERE bc.book_id=b.id AND bc.is_active) AS copies
        FROM books b JOIN genres g ON g.id=b.genre_id
        LEFT JOIN book_files f ON f.book_id=b.id
        LEFT JOIN LATERAL (
            SELECT user_id FROM action_logs
            WHERE entity_type='book' AND entity_id=b.id AND result='success'
              AND action IN ('archive_book','bulk_archive_book')
              AND new_values->>'is_active'='false'
            ORDER BY created_at DESC,id DESC LIMIT 1
        ) a ON true LEFT JOIN users u ON u.id=a.user_id
        WHERE NOT b.is_active ORDER BY b.archived_at DESC NULLS LAST,b.id DESC
    """)


@router.get("/archive")
async def archived(request: Request):
    await require_staff(request)
    return [dict(row) for row in await archive_rows(request.app.state.pool)]


@router.get("/archive/export")
async def archive_export(request: Request, query: str = "", genre_id: Id | None = None):
    await require_staff(request)
    books = await archive_rows(request.app.state.pool)
    rows = [
        [b["id"], b["title"], b["author"], b["publication_year"], b["genre"],
         b["archived_at"].isoformat() if b["archived_at"] else "", b["archived_by"],
         b["copies"], "Да" if b["pdf"] else "Нет"]
        for b in books if (genre_id is None or genre_id == b["genre_id"])
        and query.strip().lower() in (b["title"] + " " + b["author"]).lower()
    ]
    return create_csv(export_filename("archive"), [
        "ID", "Книга", "Автор", "Год", "Жанр", "Дата архива", "Сотрудник", "Экземпляры", "PDF"
    ], rows)


async def restore_locked(c, book_id, actor):
    await lock_book_identity_writes(c)
    book = await lock_catalogue_book(c, book_id)
    if not book or book["is_active"]:
        raise ValueError("Книга не найдена в архиве или уже восстановлена")
    if not key(book["title"]) or not key(book["author"]) or not await c.fetchval(
        "SELECT EXISTS(SELECT FROM genres WHERE id=$1)", book["genre_id"]
    ):
        raise ValueError("Проверьте название, автора и жанр издания")
    candidates = await c.fetch(
        "SELECT id,title,author FROM books WHERE is_active AND publication_year IS NOT DISTINCT FROM $1",
        book["publication_year"],
    )
    for other in candidates:
        if key(other["title"]) == key(book["title"]) and key(other["author"]) == key(book["author"]):
            raise ValueError(f"В фонде уже есть такое издание (№ {other['id']}). Проверьте название, автора и год.")
    await check_circulation(c, book_id)
    await c.execute("UPDATE books SET is_active=true, archived_at=NULL WHERE id=$1", book_id)
    stamp = book["archived_at"]
    await record_action(
        c, "restore_book", "book", book_id, actor,
        old_values={"is_active": False, "archived_at": stamp.isoformat() if stamp else None},
        new_values={"is_active": True, "archived_at": None},
    )


@router.post("/restore/{book_id}")
async def restore(request: Request, book_id: Id):
    user = await require_archive_staff(request, "restore_book", book_id)
    pool = request.app.state.pool
    try:
        async with pool.acquire() as c, c.transaction():
            await restore_locked(c, book_id, user.id)
    except ValueError as exc:
        await record_action(pool, "restore_book", "book", book_id, user.id,
                            result="failure", details=str(exc))
        raise HTTPException(409, str(exc)) from exc


@router.get("/inventory/{book_id}")
async def inventory(request: Request, book_id: Id):
    await require_staff(request)
    return [
        dict(r)
        for r in await request.app.state.pool.fetch(
            """
        SELECT c.id,c.inventory_number,c.is_active,l.due_date,r.expires_at,u.full_name
        FROM book_copies c LEFT JOIN loans l ON l.copy_id=c.id AND l.returned_at IS NULL
        LEFT JOIN reservations r ON r.copy_id=c.id AND r.status='active' AND r.expires_at>now()
        LEFT JOIN users u ON u.id=coalesce(l.user_id,r.user_id)
        WHERE c.book_id=$1 ORDER BY c.id""",
            book_id,
        )
    ]


@router.put("/inventory/{book_id}/{copy_id}")
async def inventory_status(request: Request, book_id: Id, copy_id: Id, value: bool):
    user = await require_staff(request)
    async with request.app.state.pool.acquire() as c, c.transaction():
        await active(c, book_id)
        row = await c.fetchrow(
            "SELECT * FROM book_copies WHERE id=$1 AND book_id=$2 FOR UPDATE",
            copy_id,
            book_id,
        )
        if not row or row["is_active"] == value:
            raise HTTPException(409, "Состояние изменилось, обновите список")
        if await is_copy_occupied(c, copy_id, await c.fetchval("SELECT now()")):
            raise HTTPException(409, "Экземпляр занят")
        await c.execute(
            "UPDATE book_copies SET is_active=$2 WHERE id=$1", copy_id, value
        )
        await record_action(
            c,
            "restore_copy" if value else "archive_copy",
            "book_copy",
            copy_id,
            user.id,
            old_values={"is_active": not value},
            new_values={"is_active": value},
        )


@router.post("/renew/{loan_id}")
async def renew(request: Request, loan_id: Id):
    user = await require_reader(request)
    async with request.app.state.pool.acquire() as c, c.transaction():
        row = await c.fetchrow(
            """UPDATE loans l SET renewed=true,due_date=l.due_date+14
            FROM book_copies bc JOIN books b ON b.id=bc.book_id
            WHERE l.id=$1 AND l.user_id=$2 AND l.copy_id=bc.id AND NOT renewed
            AND l.returned_at IS NULL AND l.due_date>=(now() AT TIME ZONE 'Europe/Moscow')::date
            RETURNING b.title,l.due_date""",
            loan_id,
            user.id,
        )
        if not row:
            raise HTTPException(409, "Продление недоступно")
        await c.execute(
            "DELETE FROM notifications WHERE entity_id=$1 AND kind='due_soon'", loan_id
        )
        await add_notification(c, user.id, "renewed", loan_id, row["title"])
        await record_action(
            c,
            "renew",
            "loan",
            loan_id,
            user.id,
            new_values={"due_date": str(row["due_date"])},
        )


class Genre(BaseModel):
    name: str = Field(max_length=100)


@router.api_route("/genres/{genre_id}", methods=["PUT", "DELETE"])
async def genre(
    request: Request,
    genre_id: Annotated[int, Field(ge=0, le=2147483647)],
    data: Genre | None = None,
):
    admin = await require_admin(request)
    name = data.name.strip() if data else ""
    try:
        async with request.app.state.pool.acquire() as c, c.transaction():
            await c.execute("LOCK TABLE genres IN SHARE ROW EXCLUSIVE MODE")
            old = await c.fetchval("SELECT name FROM genres WHERE id=$1", genre_id)
            if genre_id and not old:
                raise HTTPException(404, "Жанр не найден")
            if request.method == "DELETE":
                if not old:
                    raise HTTPException(400, "Выберите жанр")
                await c.execute("DELETE FROM genres WHERE id=$1", genre_id)
            else:
                if not name or any(
                    r["name"].casefold() == name.casefold()
                    for r in await c.fetch(
                        "SELECT name FROM genres WHERE id<>$1", genre_id
                    )
                ):
                    raise HTTPException(400, "Введите уникальное название жанра")
                if genre_id:
                    await c.execute(
                        "UPDATE genres SET name=$2 WHERE id=$1", genre_id, name
                    )
                else:
                    genre_id = await c.fetchval(
                        "INSERT INTO genres(name) VALUES($1) RETURNING id", name
                    )
            await record_action(
                c,
                "manage_genre",
                "genre",
                genre_id,
                admin.id,
                old_values={"name": old},
                new_values={"name": name or None},
            )
    except asyncpg.ForeignKeyViolationError as exc:
        raise HTTPException(409, "Жанр используется в каталоге или архиве") from exc
