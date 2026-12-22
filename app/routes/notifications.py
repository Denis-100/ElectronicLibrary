"""Authenticated endpoints scoped to the current user's inbox."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel

from app.modules.notifications import (
    NotificationKind, list_notifications, mark_notifications_read,
)
from app.routes.auth import get_current_user


router = APIRouter(prefix="/api/me/notifications", tags=["Уведомления"])
MAX_NOTIFICATION_ID = 2_147_483_647


class NotificationItem(BaseModel):
    id: int
    kind: NotificationKind
    entity_id: int
    book_title: str
    created_at: datetime
    read_at: datetime | None


class UnreadStatus(BaseModel):
    unread_count: int


class NotificationFeed(UnreadStatus):
    items: list[NotificationItem]
    next_before_id: int | None


@router.get("", response_model=NotificationFeed)
async def my_notifications(
    request: Request,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    before_id: Annotated[int | None, Query(ge=1, le=MAX_NOTIFICATION_ID)] = None,
):
    user = await get_current_user(request)
    response.headers["Cache-Control"] = "no-store"
    await request.app.state.pool.execute("""
        INSERT INTO notifications(user_id,kind,entity_id,book_title)
        SELECT l.user_id, CASE WHEN l.due_date < d THEN 'overdue' ELSE 'due_soon' END,
               l.id,b.title FROM loans l JOIN book_copies c ON c.id=l.copy_id
        JOIN books b ON b.id=c.book_id
        CROSS JOIN (SELECT (now() AT TIME ZONE 'Europe/Moscow')::date d) t
        WHERE l.user_id=$1 AND l.returned_at IS NULL AND l.due_date<=d+1
        ON CONFLICT DO NOTHING
    """,user.id)
    return await list_notifications(request.app.state.pool, user.id, limit, before_id)


@router.patch("/read-all", response_model=UnreadStatus)
async def mark_all_read(request: Request):
    user = await get_current_user(request)
    count = await mark_notifications_read(request.app.state.pool, user.id)
    return {"unread_count": count}


@router.patch("/{notification_id}/read", response_model=UnreadStatus)
async def mark_read(
    request: Request, notification_id: Annotated[int, Path(ge=1, le=MAX_NOTIFICATION_ID)]
):
    user = await get_current_user(request)
    count = await mark_notifications_read(request.app.state.pool, user.id, notification_id)
    if count is None:
        raise HTTPException(404, "Уведомление не найдено")
    return {"unread_count": count}
