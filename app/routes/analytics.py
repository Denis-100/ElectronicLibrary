from datetime import date
from fastapi import APIRouter, Request, HTTPException

from app.modules.analytics import get_statistics
from app.routes.auth import require_staff
from app.modules.export import create_csv, export_filename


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

@router.get("/export")
async def export_statistics(
    request: Request,
    start_date: date,
    end_date: date
):
    await require_staff(request)

    try:
        data = await get_statistics(
            request.app.state.pool,
            start_date,
            end_date
        )

        headers = ["Раздел", "Название", "Значение"]

        rows = [
            ["Период", "Начальная дата", start_date],
            ["Период", "Конечная дата", end_date],

            ["Статистика", "Резервирования",
             data["reservations_count"]],

            ["Статистика", "Выдано книг",
             data["loans_count"]],

            ["Статистика", "Возвращено книг",
             data["returns_count"]],

            ["Статистика", "Активные читатели",
             data["active_readers_count"]],

            ["Статистика", "Возвраты с просрочкой",
             data["overdue_returns_count"]]
        ]

        for book in data["popular_books"]:
            rows.append([
                "Популярность книг",
                f'{book["title"]} — {book["author"]} (ID {book["id"]})',
                book["count"]
            ])

        for genre in data["genre_statistics"]:
            rows.append([
                "Выдачи по жанрам",
                genre["name"],
                genre["count"]
            ])

        filename = export_filename(f"analytics_{start_date}_{end_date}")

        return create_csv(filename, headers, rows)

    except ValueError as e:
        raise HTTPException(400, detail=str(e))

    except Exception:
        raise HTTPException(
            500, "Не удалось сформировать отчёт"
        )