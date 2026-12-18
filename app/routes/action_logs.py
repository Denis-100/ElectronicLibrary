from datetime import date
from fastapi import APIRouter, Request, HTTPException, Response

from app.modules.action_logs import get_action_logs
from app.routes.auth import require_admin, require_staff


router = APIRouter(
    prefix="/api/logs",
    tags=["Журнал действий"]
)


@router.get("")
async def logs(
    request: Request,
    response: Response,
    action: str | None = None,
    user_id: int | None = None,
    result: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    subject_user_id: int | None = None
):
    if subject_user_id is None:
        await require_staff(request)
    else:
        await require_admin(request)
        response.headers["Cache-Control"] = "no-store"

    try:
        return await get_action_logs(
            request.app.state.pool,
            action,
            user_id,
            result,
            start_date,
            end_date,
            subject_user_id=subject_user_id
        )

    except ValueError as e:
        raise HTTPException(400, detail=str(e))
