import asyncpg
from datetime import date, datetime, time, timedelta, timezone


async def get_statistics(
    pool: asyncpg.Pool,
    start_date: date,
    end_date: date
) -> dict:

    if start_date > end_date:
        raise ValueError("Начальная дата позже конечной")

    library_timezone = timezone(timedelta(hours=3))

    start = datetime.combine(
        start_date, time.min, tzinfo=library_timezone
    )

    end = datetime.combine(
        end_date, time.max, tzinfo=library_timezone
    )

    async with pool.acquire() as conn, conn.transaction(
    isolation="repeatable_read",
    readonly=True
):

        row = await conn.fetchrow(
            """
            SELECT
                (
                    SELECT COUNT(*)
                    FROM reservations
                    WHERE created_at BETWEEN $1 AND $2
                ) AS reservations_count,

                (
                    SELECT COUNT(*)
                    FROM loans
                    WHERE issued_at BETWEEN $1 AND $2
                ) AS loans_count,

                (
                    SELECT COUNT(*)
                    FROM loans
                    WHERE returned_at BETWEEN $1 AND $2
                ) AS returns_count,

                (
                    SELECT COUNT(DISTINCT user_id)
                    FROM loans
                    WHERE issued_at BETWEEN $1 AND $2
                ) AS active_readers_count,

                (
                    SELECT COUNT(*)
                    FROM loans
                    WHERE returned_at BETWEEN $1 AND $2
                    AND timezone(
                        INTERVAL '3 hours', returned_at
                    )::DATE > due_date
                ) AS overdue_returns_count
            """,
            start,
            end
        )

        popular_books = await conn.fetch(
            """
            SELECT
                b.id,
                b.title,
                b.author,
                COUNT(*) AS count
            FROM loans l
            JOIN book_copies bc ON bc.id = l.copy_id
            JOIN books b ON b.id = bc.book_id
            WHERE l.issued_at BETWEEN $1 AND $2
            GROUP BY b.id, b.title, b.author
            ORDER BY count DESC, b.id
            LIMIT 10
            """,
            start,
            end
        )

        genre_statistics = await conn.fetch(
            """
            SELECT
                g.id,
                g.name,
                COUNT(*) AS count
            FROM loans l
            JOIN book_copies bc ON bc.id = l.copy_id
            JOIN books b ON b.id = bc.book_id
            JOIN genres g ON g.id = b.genre_id
            WHERE l.issued_at BETWEEN $1 AND $2
            GROUP BY g.id, g.name
            ORDER BY count DESC, g.id
            """,
            start,
            end
        )

    if row is None:
        raise RuntimeError("Не удалось получить статистику")

    return {
        **dict(row),
        "popular_books": [
            dict(book) for book in popular_books
        ],
        "genre_statistics": [
            dict(genre) for genre in genre_statistics
        ]
    }