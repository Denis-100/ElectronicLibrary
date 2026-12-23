import asyncio
from app.routes.library import validate_file
from fastapi import Path, File, Form, UploadFile, APIRouter, Request, HTTPException

from app.modules.catalog import search_books, get_book, list_available_copies
from app.routes.auth import require_reader, require_staff, require_archive_staff
from app.modules.reservations import reserve_book
from app.modules.catalog import MAX_COPIES_PER_OPERATION, add_book, add_copies, staff_book_copy_counts, update_book
from app.modules.export import create_csv, export_filename
from app.modules.action_logs import record_action
from app.modules.catalog import archive_book

from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/books", tags=["Каталог"])


class BookCreateRequest(BaseModel):
    title: str
    author: str
    genre_id: int
    publication_year: int | None = None

    copies_count: int = Field(default=0, ge=0, le=MAX_COPIES_PER_OPERATION, strict=True)


class CopiesRequest(BaseModel):
    count: int = Field(ge=1, le=MAX_COPIES_PER_OPERATION, strict=True)


@router.get("")
async def get_books(
    request: Request,
    query: str = "",
    genre_id: int | None = None,
    publication_year: int | None = None,
    available: bool | None = None,
    sort_by: str = "title",
    sort_order: str = "asc",
    pdf_only: bool = False
):
    pool = request.app.state.pool

    try:
        return await search_books(
            pool,
            query,
            genre_id,
            publication_year,
            available,
            sort_by,
            sort_order, pdf_only=pdf_only
        )

    except ValueError as e:
        raise HTTPException(400, detail=str(e))

@router.post("/{book_id}/reserve", status_code=201)
async def reserve(request: Request, book_id: int):

    user = await require_reader(request)
    pool = request.app.state.pool

    try:
        return await reserve_book(
            pool,
            user.id,
            book_id
        )

    except ValueError as e:

        await record_action(
            pool,
            action="reserve_book",
            entity_type="book",
            entity_id=book_id,
            user_id=user.id,
            result="failure",
            details=str(e)
        )

        raise HTTPException(400, detail=str(e))

@router.post("/with-files", status_code=201)
async def upload_book(
    request: Request, metadata: str = Form(), description: str = Form("", max_length=4000),
    cover: UploadFile | None = File(None), pdf: UploadFile | None = File(None),
):
    user = await require_staff(request)
    try:
        data = BookCreateRequest.model_validate_json(metadata)
    except ValueError:
        raise HTTPException(400, "Проверьте поля книги")
    files = {}
    for kind, upload, mb in (("cover", cover, 5), ("pdf", pdf, 25)):
        if upload is None:
            continue
        limit = mb * 1024 * 1024
        raw = await upload.read(limit + 1)
        if len(raw) > limit:
            raise HTTPException(413, f"Размер файла превышает {mb} МБ")
        files[kind] = await asyncio.to_thread(validate_file, kind, raw)
    return await save_book(request, data, user, description=description.strip(), **files)


@router.post("", status_code=201)
async def create_book(
    request: Request,
    data: BookCreateRequest
):
    user = await require_staff(request)
    return await save_book(request, data, user)


async def save_book(request, data, user, **extras):
    pool = request.app.state.pool
    try:
        return await add_book(
            pool,
            data.title,
            data.author,
            data.genre_id,
            data.publication_year,
            actor_id=user.id,
            copies_count=data.copies_count, **extras,
        )

    except ValueError as e:

        await record_action(
            pool,
            action="create_book",
            entity_type="book",
            entity_id=None,
            user_id=user.id,
            result="failure",
            details=str(e)
        )

        raise HTTPException(400, detail=str(e))

@router.get("/genres")
async def get_genres(request: Request):
    pool = request.app.state.pool

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, name FROM genres ORDER BY name"
        )

    return [dict(row) for row in rows]

@router.get("/export")
async def export_books(
    request: Request,
    query: str = "",
    genre_id: int | None = None,
    publication_year: int | None = None,
    available: bool | None = None,
    sort_by: str = "title",
    sort_order: str = "asc",
    pdf_only: bool = False,
    favorites: bool = False,
):
    reader = await require_reader(request) if favorites else None
    try:
        books = await search_books(
            request.app.state.pool,
            query,
            genre_id,
            publication_year,
            available,
            sort_by,
            sort_order, pdf_only=pdf_only
        )

        if reader:
            rows = await request.app.state.pool.fetch(
                "SELECT book_id FROM reader_books WHERE user_id=$1 AND favorite", reader.id
            )
            ids = {row["book_id"] for row in rows}
            books = [book for book in books if book.id in ids]
        genres = await get_genres(request)

        genre_names = {
            genre["id"]: genre["name"]
            for genre in genres
        }

        headers = [
            "ID",
            "Название",
            "Автор",
            "Жанр",
            "Год издания"
        ]

        rows = [
            [
                book.id,
                book.title,
                book.author,
                genre_names.get(book.genre_id, ""),
                book.publication_year
            ]
            for book in books
        ]

        is_filtered = (
            favorites or pdf_only or bool(query.strip())
            or genre_id is not None
            or publication_year is not None
            or available is not None
        )

        prefix = "catalog_filtered" if is_filtered else "catalog_full"

        return create_csv(
            export_filename(prefix), headers, rows
        )

    except ValueError as e:
        raise HTTPException(400, detail=str(e))

    except Exception:
        raise HTTPException(
            500, "Не удалось сформировать CSV"
        )

@router.get("/copy-counts")
async def get_staff_copy_counts(request: Request):
    await require_staff(request)
    return await staff_book_copy_counts(request.app.state.pool)


@router.post("/{book_id}/copies", status_code=201)
async def add_book_copies(request: Request, book_id: int, data: CopiesRequest):
    staff = await require_staff(request)
    pool = request.app.state.pool
    try:
        return await add_copies(pool, book_id, data.count, staff.id)
    except ValueError as exc:
        await record_action(
            pool, action="create_copies", entity_type="book",
            entity_id=book_id if 0 < book_id <= 2147483647 else None,
            user_id=staff.id, result="failure", details=str(exc),
        )
        raise HTTPException(400, detail=str(exc)) from exc


@router.get("/{book_id}")
async def get_book_by_id(request: Request, book_id: int):
    pool = request.app.state.pool

    if book_id <= 0:
        raise HTTPException(400, "Некорректный ID")

    book = await get_book(pool, book_id)

    if book is None or not book.is_active:
        raise HTTPException(404, "Книга не найдена")

    return book

@router.get("/{book_id}/availability")
async def get_availability(request: Request, book_id: int):
    book = await get_book_by_id(request, book_id)

    pool = request.app.state.pool
    copies = await list_available_copies(pool, book.id)

    return {"available_count": len(copies)}

@router.put("/{book_id}")
async def edit_book(
    request: Request,
    book_id: int,
    data: BookCreateRequest
):
    user = await require_staff(request)
    pool = request.app.state.pool

    try:
        book = await get_book_by_id(request, book_id)

        return await update_book(
            pool,
            book_id,
            data.title,
            data.author,
            data.genre_id,
            data.publication_year,
            book.description,
            actor_id=user.id
        )

    except (ValueError, HTTPException) as e:

        details = e.detail if isinstance(e, HTTPException) else str(e)

        await record_action(
            pool,
            action="update_book",
            entity_type="book",
            entity_id=book_id,
            user_id=user.id,
            result="failure",
            details=str(details)
        )

        if isinstance(e, HTTPException):
            raise

        raise HTTPException(400, detail=details)

@router.post("/{book_id}/archive")
async def archive(request: Request, book_id: int = Path(gt=0, le=2147483647)):

    user = await require_archive_staff(request, "archive_book", book_id)
    pool = request.app.state.pool

    try:
        return await archive_book(
            pool,
            book_id,
            actor_id=user.id
        )

    except ValueError as e:

        await record_action(
            pool,
            action="archive_book",
            entity_type="book",
            entity_id=book_id,
            user_id=user.id,
            result="failure",
            details=str(e)
        )

        raise HTTPException(400, detail=str(e))
