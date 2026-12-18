"""Личные данные: идентификатор владельца берётся только из сессии."""
from fastapi import APIRouter, HTTPException, Request

from app.modules.loans import list_user_loans
from app.modules.reservations import cancel_reservation, list_user_reservations
from app.routes.auth import get_current_user, require_reader

router = APIRouter(prefix="/api/me", tags=["Личный кабинет"])


@router.get("/reservations")
async def my_reservations(request: Request):
    user = await get_current_user(request)
    return await list_user_reservations(request.app.state.pool, user.id)


@router.get("/loans")
async def my_loans(request: Request):
    user = await get_current_user(request)
    return await list_user_loans(request.app.state.pool, user.id)


@router.post("/reservations/{reservation_id}/cancel")
async def cancel_my_reservation(request: Request, reservation_id: int):
    user = await require_reader(request)
    try:
        return await cancel_reservation(
            request.app.state.pool, user.id, reservation_id
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
