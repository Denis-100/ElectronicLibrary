from datetime import date
from fastapi import APIRouter, Request, HTTPException

from app.modules.analytics import get_statistics
from app.routes.auth import require_staff


router = APIRouter(
    prefix="/api/analytics",
    tags=["Аналитика"]
)


@router.get("")
async def statistics(
    request: Request,
    start_date: date,
    end_date: date
):
    await require_staff(request)

    try:
        return await get_statistics(
            request.app.state.pool,
            start_date,
            end_date
        )

    except ValueError as e:
        raise HTTPException(400, detail=str(e))