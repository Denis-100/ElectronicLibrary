import asyncpg
from datetime import datetime
from asyncpg.pool import PoolConnectionProxy

async def is_copy_occupied(
        conn: asyncpg.Connection | PoolConnectionProxy,
        copy_id: int,
        now: datetime
) -> bool:

    result =  await conn.fetchval(
        """
        SELECT EXISTS(
            SELECT 1 FROM loans
            WHERE copy_id = $1
            AND returned_at IS NULL
        )
        OR EXISTS(
            SELECT 1 FROM reservations
            WHERE copy_id = $1
            AND status = 'active'
            AND expires_at > $2
        )
        """,
        copy_id,
        now
    )

    return bool(result)