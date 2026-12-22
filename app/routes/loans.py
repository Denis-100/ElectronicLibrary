"""Операции выдачи и возврата для сотрудников."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.modules.loans import (
    issue_book, return_book, circulation_options, staff_active_loans
)
from app.routes.auth import require_staff
from app.modules.action_logs import record_action

router = APIRouter(prefix="/api/loans", tags=["Выдачи"])


class IssueRequest(BaseModel):
    replace_reservation: int | None = Field(default=None, gt=0)
    user_id: int = Field(gt=0, le=2147483647)
    copy_id: int = Field(gt=0, le=2147483647)


@router.post("", status_code=201)
async def issue(request: Request, data: IssueRequest):
    staff = await require_staff(request)
    try:
        return await issue_book(
            request.app.state.pool, data.user_id, data.copy_id, staff.id, data.replace_reservation
        )
    except ValueError as exc:
        await record_action(
            request.app.state.pool, action="issue_book", entity_type="book_copy",
            entity_id=data.copy_id, user_id=staff.id, result="failure", details=str(exc),
        )
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/{loan_id}/return")
async def return_loan(request: Request, loan_id: int):
    staff = await require_staff(request)
    try:
        if not 0 < loan_id <= 2147483647:
            raise ValueError("Некорректный ID выдачи")
        return await return_book(request.app.state.pool, loan_id, staff.id)
    except ValueError as exc:
        await record_action(
            request.app.state.pool, action="return_book", entity_type="loan",
            entity_id=loan_id if 0 < loan_id <= 2147483647 else None,
            user_id=staff.id, result="failure", details=str(exc),
        )
        raise HTTPException(400, detail=str(exc)) from exc

@router.get("/options")
async def issue_options(request: Request, response: Response, include_email: bool = False):
    await require_staff(request)
    response.headers["Cache-Control"] = "no-store"
    return await circulation_options(request.app.state.pool, include_email=include_email)


@router.get("/active")
async def active_loans(request: Request):
    await require_staff(request)
    return await staff_active_loans(request.app.state.pool)
