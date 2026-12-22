"""Personal event inbox; no notifications are sent outside the library."""

from typing import Literal

import asyncpg


NotificationKind = Literal["reservation_created", "loan_issued", "loan_returned", "due_soon", "overdue", "renewed"]


async def add_notification(
    conn: asyncpg.Connection, user_id: int, kind: NotificationKind,
    entity_id: int, book_title: str,
) -> None:
    """The caller owns the transaction containing the matching business event."""
    await conn.execute(
        """
        INSERT INTO notifications (user_id, kind, entity_id, book_title)
        VALUES ($1, $2, $3, $4)
        """,
        user_id, kind, entity_id, book_title,
    )


async def unread_count(conn: asyncpg.Connection, user_id: int) -> int:
    return await conn.fetchval(
        "SELECT COUNT(*) FROM notifications WHERE user_id = $1 AND read_at IS NULL",
        user_id,
    )


async def list_notifications(
    pool: asyncpg.Pool, user_id: int, limit: int, before_id: int | None,
) -> dict:
    async with pool.acquire() as conn, conn.transaction(
        isolation="repeatable_read", readonly=True
    ):
        rows = await conn.fetch(
            """
            SELECT id, kind, entity_id, book_title, created_at, read_at
            FROM notifications
            WHERE user_id = $1 AND ($2::INTEGER IS NULL OR id < $2)
            ORDER BY id DESC
            LIMIT $3
            """,
            user_id, before_id, limit + 1,
        )
        count = await unread_count(conn, user_id)

    return {
        "items": [dict(row) for row in rows[:limit]],
        "unread_count": count,
        "next_before_id": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


async def mark_notifications_read(
    pool: asyncpg.Pool, user_id: int, notification_id: int | None = None,
) -> int | None:
    async with pool.acquire() as conn, conn.transaction():
        if notification_id is None:
            await conn.execute(
                """
                UPDATE notifications SET read_at = GREATEST(created_at, NOW())
                WHERE user_id = $1 AND read_at IS NULL
                """,
                user_id,
            )
        else:
            marked = await conn.fetchval(
                """
                UPDATE notifications SET read_at = GREATEST(created_at, NOW())
                WHERE user_id = $1 AND id = $2 AND read_at IS NULL
                RETURNING id
                """,
                user_id, notification_id,
            )
            if marked is None and not await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM notifications WHERE user_id = $1 AND id = $2)",
                user_id, notification_id,
            ):
                return None

        return await unread_count(conn, user_id)
