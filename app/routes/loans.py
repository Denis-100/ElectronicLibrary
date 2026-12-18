"""Операции выдачи и возврата для сотрудников."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.modules.loans import (
    issue_book, return_book, circulation_options, staff_active_loans
)
from app.routes.auth import require_staff

router = APIRouter(prefix="/api/loans", tags=["Выдачи"])


class IssueRequest(BaseModel):
    user_id: int = Field(gt=0)
    copy_id: int = Field(gt=0)


@router.post("", status_code=201)
async def issue(request: Request, data: IssueRequest):
    staff = await require_staff(request)
    try:
        return await issue_book(
            request.app.state.pool, data.user_id, data.copy_id, staff.id
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/{loan_id}/return")
async def return_loan(request: Request, loan_id: int):
    staff = await require_staff(request)
    try:
        return await return_book(request.app.state.pool, loan_id, staff.id)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

@router.get("/options")
async def issue_options(request: Request):
    await require_staff(request)
    return await circulation_options(request.app.state.pool)


@router.get("/active")
async def active_loans(request: Request):
    await require_staff(request)
    return await staff_active_loans(request.app.state.pool)
