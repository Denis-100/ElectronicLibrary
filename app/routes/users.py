"""Административные API управления учётными записями (КТ11)."""

from fastapi import APIRouter, HTTPException, Path, Request, Response
from pydantic import BaseModel
from typing import Literal

from app.modules.users import get_user_activity, list_users, set_user_active, set_user_role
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


@router.get("/{user_id}/activity")
async def user_activity(
    request: Request, response: Response, user_id: int = Path(ge=1, le=2_147_483_647)
):
    await require_admin(request)
    activity = await get_user_activity(request.app.state.pool, user_id)
    if activity is None:
        raise HTTPException(404, detail="Пользователь не найден", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return activity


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

class AccountRoleRequest(BaseModel):
    role: Literal["reader", "librarian", "admin"]


@router.patch("/{user_id}/role")
async def update_account_role(
    request: Request, user_id: int, data: AccountRoleRequest
):
    admin = await require_admin(request)
    try:
        user = await set_user_role(
            request.app.state.pool, admin.id, user_id, data.role
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

    # get_current_user reads the current role from PostgreSQL on each request.
    return public_user(user)
