import asyncpg
import json
from datetime import date


async def record_action(
    db: asyncpg.Pool | asyncpg.Connection | asyncpg.pool.PoolConnectionProxy,
    action: str,
    entity_type: str,
    entity_id: int | None,
    user_id: int | None,
    result: str = "success",
    old_values: dict | None = None,
    new_values: dict | None = None,
    details: str | None = None
) -> None:

    await db.execute(
        """
        INSERT INTO action_logs (
            action, entity_type, entity_id,
            user_id, result, old_values,
            new_values, details
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        """,
        action,
        entity_type,
        entity_id,
        user_id,
        result,
        json.dumps(old_values, ensure_ascii=False)
            if old_values is not None else None,
        json.dumps(new_values, ensure_ascii=False)
            if new_values is not None else None,
        details
    )


async def get_action_logs(
    pool: asyncpg.Pool,
    action: str | None = None,
    user_id: int | None = None,
    result: str | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    *,
    subject_user_id: int | None = None
) -> list[dict]:

    if start_date and end_date and start_date > end_date:
        raise ValueError("Некорректный период")

    if result is not None and result not in ("success", "failure"):
        raise ValueError("Некорректный результат операции")

    if user_id is not None and user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    if subject_user_id is not None and not 1 <= subject_user_id <= 2_147_483_647:
        raise ValueError("Некорректный ID аккаунта")

    async with pool.acquire() as conn:

        rows = await conn.fetch(
            """
            SELECT l.*, u.full_name AS user_name
            FROM action_logs l
            LEFT JOIN users u ON u.id = l.user_id

            WHERE ($1::TEXT IS NULL OR l.action = $1)
            AND ($2::INTEGER IS NULL OR l.user_id = $2)
            AND ($3::TEXT IS NULL OR l.result = $3)

            AND (
                $4::DATE IS NULL
                OR timezone(INTERVAL '3 hours', l.created_at)::DATE >= $4
            )

            AND (
                $5::DATE IS NULL
                OR timezone(INTERVAL '3 hours', l.created_at)::DATE <= $5
            )

            AND (
                $6::INTEGER IS NULL
                OR (l.entity_type = 'user' AND l.entity_id = $6)
            )

            ORDER BY l.created_at DESC, l.id DESC
            """,
            action,
            user_id,
            result,
            start_date,
            end_date,
            subject_user_id
        )

    logs = []

    for row in rows:
        log = dict(row)

        for field in ("old_values", "new_values"):
            if log[field] is not None:
                log[field] = json.loads(log[field])

        logs.append(log)

    return logs