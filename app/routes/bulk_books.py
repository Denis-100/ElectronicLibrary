from typing import Annotated, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.bulk_books import apply_bulk
from app.routes.auth import require_staff

router = APIRouter(prefix="/api/books/bulk", tags=["Массовые операции"])
MAX_SELECTION = 100
BookId = Annotated[int, Field(ge=1, le=2147483647, strict=True)]


class BulkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book_ids: list[BookId] = Field(min_length=1, max_length=MAX_SELECTION)
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def must_confirm(cls, value):
        if value is not True:
            raise ValueError("Подтвердите массовое действие")
        return value

    @field_validator("book_ids")
    @classmethod
    def distinct_ids(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Каждая книга должна быть указана один раз")
        return values


class BulkGenreRequest(BulkRequest):
    genre_id: BookId


@router.post("/archive")
async def archive(request: Request, response: Response, data: BulkRequest):
    staff = await require_staff(request)
    response.headers["Cache-Control"] = "no-store"
    return await apply_bulk(request.app.state.pool, staff.id, data.book_ids)


@router.post("/genre")
async def change_genre(request: Request, response: Response, data: BulkGenreRequest):
    staff = await require_staff(request)
    response.headers["Cache-Control"] = "no-store"
    return await apply_bulk(
        request.app.state.pool, staff.id, data.book_ids, genre_id=data.genre_id,
    )
