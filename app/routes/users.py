"""Административные API управления учётными записями (КТ11)."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.modules.users import list_users, set_user_active
from app.routes.auth import (
    invalidate_user_sessions, public_user, require_admin
)

router = APIRouter(prefix="/api/users", tags=["Пользователи"])


class AccountStatusRequest(BaseModel):
    is_active: bool


@router.get("")
async def get_users(
    request: Request,
    query: str = "",
    role: str | None = None,
    is_active: bool | None = None
):
    await require_admin(request)
    try:
        users = await list_users(
            request.app.state.pool, query, role, is_active
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

    return [public_user(user) for user in users]


@router.patch("/{user_id}/active")
async def update_account_status(
    request: Request,
    user_id: int,
    data: AccountStatusRequest
):
    admin = await require_admin(request)
    try:
        user = await set_user_active(
            request.app.state.pool,
            admin.id,
            user_id,
            data.is_active
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

    if not user.is_active:
        invalidate_user_sessions(request, user.id)

    return public_user(user)
