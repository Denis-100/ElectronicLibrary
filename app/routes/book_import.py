from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.modules.book_import import (
    COLUMNS, MAX_BYTES, error_report, import_confirmed, parse_csv, validate_preview,
)
from app.modules.export import create_csv
from app.routes.auth import require_staff

router = APIRouter(prefix="/api/books/import", tags=["Импорт книг"])
TTL_SECONDS = 600
MAX_PREVIEWS = 16


class ConfirmImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_id: str = Field(pattern=r"^[a-f0-9]{32}$")


def pending(request):
    if not hasattr(request.app.state, "book_import_previews"):
        request.app.state.book_import_previews = {}
    return request.app.state.book_import_previews


def expire(cache, now):
    for token, (deadline, *_rest) in tuple(cache.items()):
        if deadline <= now:
            del cache[token]


@router.get("/template")
async def template(request: Request):
    await require_staff(request)
    return create_csv("books_template.csv", COLUMNS, [])


@router.post("/preview")
async def preview(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    user = await require_staff(request)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "text/csv":
        raise HTTPException(415, "Ожидается файл CSV (text/csv)")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Размер CSV не должен превышать 1 МиБ")
        raw.extend(chunk)

    try:
        records = parse_csv(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    async with request.app.state.pool.acquire() as conn:
        rows = await validate_preview(conn, records)
    token = uuid4().hex
    cache = pending(request)
    now = monotonic()
    expire(cache, now)
    session = request.cookies.get("session")
    for previous, (_end, owner, prior_session, _rows) in tuple(cache.items()):
        if (owner, prior_session) == (user.id, session):
            del cache[previous]
    while len(cache) >= MAX_PREVIEWS:
        del cache[next(iter(cache))]
    cache[token] = now + TTL_SECONDS, user.id, session, rows
    ready_count = sum(r.reason is None for r in rows)
    visible_rows = [r.dto("ready" if r.reason is None else "rejected") for r in rows]
    return {
        "preview_id": token,
        "rows": visible_rows,
        "report_csv": error_report(visible_rows),
        "ready_count": ready_count,
        "rejected_count": len(rows) - ready_count,
    }


@router.post("/confirm")
async def confirm(request: Request, response: Response, data: ConfirmImport):
    response.headers["Cache-Control"] = "no-store"
    user = await require_staff(request)
    cache = pending(request)
    expire(cache, monotonic())
    preview = cache.get(data.preview_id)
    if preview is None or preview[1:3] != (user.id, request.cookies.get("session")):
        raise HTTPException(409, "Предпросмотр недоступен. Проверьте файл заново.")
    del cache[data.preview_id]
    try:
        return await import_confirmed(request.app.state.pool, preview[3], user.id)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
