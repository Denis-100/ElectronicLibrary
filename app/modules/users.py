import asyncio
import asyncpg
from pwdlib import PasswordHash
from app.models import User
from pydantic import EmailStr, TypeAdapter, ValidationError
from app.modules.action_logs import record_action

hasher = PasswordHash.recommended()
email_adapter = TypeAdapter(EmailStr)


def validate_email(email: str) -> str:
    try:
        return email_adapter.validate_python(email.strip()).lower()
    except ValidationError:
        raise ValueError("Некорректный адрес электронной почты")


def validate_full_name(full_name: str) -> str:

    full_name = full_name.strip()

    if not full_name or len(full_name) > 150:
        raise ValueError("Некорректное имя пользователя")

    return full_name



async def register_user(
    pool: asyncpg.Pool,
    full_name: str,
    email: str,
    password: str
) -> User:

    full_name = validate_full_name(full_name)
    email = validate_email(email)

    if not 8 <= len(password) <= 128:
        raise ValueError("Пароль должен содержать от 8 до 128 символов")

    password_hash = await asyncio.to_thread(hasher.hash, password)

    async with pool.acquire() as conn, conn.transaction():
        try:
            row = await conn.fetchrow(
                """
                INSERT INTO users (full_name, email, password_hash, role)
                VALUES ($1, $2, $3, 'reader')
                RETURNING *
                """,
                full_name,
                email,
                password_hash
            )

        except asyncpg.UniqueViolationError:
            raise ValueError("Пользователь с таким email уже существует")

        user = User(**dict(row))

        await record_action(
            conn,
            action="register",
            entity_type="user",
            entity_id=user.id,
            user_id=user.id,
            new_values={
                "full_name": user.full_name,
                "email": user.email,
                "role": user.role
            }
        )

        return user


async def authenticate_user(
        pool: asyncpg.Pool,
        email: str,
        password: str
) -> User:

    email = validate_email(email)

    if not 8 <= len(password) <= 128:
        raise ValueError("Неверный email или пароль")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM users WHERE email = $1", email
        )

    if row is None:
        raise ValueError("Неверный email или пароль")

    user = User(**dict(row))

    valid_password = await asyncio.to_thread(hasher.verify, password, user.password_hash)

    if not valid_password:
        raise ValueError("Неверный email или пароль")

    if not user.is_active:
        raise ValueError("Учётная запись заблокирована")

    return user


async def get_user(
        pool: asyncpg.Pool,
        user_id: int
) -> User | None:

    if user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM users WHERE id = $1", user_id
        )

        if row is None:
            return None

        return User(**dict(row))


async def list_users(
    pool: asyncpg.Pool,
    query: str = "",
    role: str | None = None,
    is_active: bool | None = None
) -> list[User]:

    query = query.strip()

    if role is not None and role not in (
        "reader", "librarian", "admin"
    ):
        raise ValueError("Некорректная роль")

    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM users
            WHERE (
                full_name ILIKE $1
                OR email ILIKE $1
            )
            AND (
                $2::VARCHAR IS NULL
                OR role = $2
            )
            AND (
                $3::BOOLEAN IS NULL
                OR is_active = $3
            )
            ORDER BY full_name, id
            """,
            f"%{query}%",
            role,
            is_active
        )

    return [User(**dict(row)) for row in rows]


async def get_user_activity(pool: asyncpg.Pool, user_id: int) -> dict | None:
    """One read-only view over account metadata and its two log relationships."""
    async with pool.acquire() as conn, conn.transaction(
        isolation="repeatable_read", readonly=True
    ):
        identity = await conn.fetchrow(
            """
            SELECT id, full_name, role, is_active, created_at
            FROM users WHERE id = $1
            """,
            user_id,
        )
        if identity is None:
            return None

        stats = await conn.fetchrow(
            """
            SELECT COUNT(*) FILTER (WHERE user_id = $1) AS actions_performed,
                   COUNT(*) FILTER (
                       WHERE entity_type = 'user' AND entity_id = $1
                   ) AS actions_about_account,
                   MAX(created_at) FILTER (
                       WHERE user_id = $1 AND action = 'login' AND result = 'success'
                   ) AS last_successful_login
            FROM action_logs
            WHERE user_id = $1 OR (entity_type = 'user' AND entity_id = $1)
            """,
            user_id,
        )
        recent = await conn.fetch(
            """
            SELECT action, result, created_at,
                   CASE
                       WHEN user_id = $1 AND entity_type = 'user' AND entity_id = $1 THEN 'both'
                       WHEN user_id = $1 THEN 'actor'
                       ELSE 'subject'
                   END AS relation
            FROM action_logs
            WHERE user_id = $1 OR (entity_type = 'user' AND entity_id = $1)
            ORDER BY created_at DESC, id DESC
            LIMIT 6
            """,
            user_id,
        )
    return {"user": dict(identity), **dict(stats), "recent": [dict(row) for row in recent]}

async def update_user(
    pool: asyncpg.Pool,
    user_id: int,
    full_name: str,
    email: str,
    current_password: str | None = None
) -> User:
    """Изменить собственные поля; смена email требует повторной проверки пароля."""
    full_name = validate_full_name(full_name)
    email = validate_email(email)

    if user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    async with pool.acquire() as conn, conn.transaction():
        old_row = await conn.fetchrow(
            "SELECT * FROM users WHERE id = $1 FOR UPDATE", user_id
        )
        if old_row is None or not old_row["is_active"]:
            raise ValueError("Пользователь не найден или заблокирован")

        if email != old_row["email"]:
            if not current_password or not await asyncio.to_thread(
                hasher.verify, current_password, old_row["password_hash"]
            ):
                raise ValueError("Для изменения email требуется текущий пароль")

        try:
            row = await conn.fetchrow(
                """
                UPDATE users
                SET full_name = $2, email = $3
                WHERE id = $1
                RETURNING *
                """,
                user_id, full_name, email
            )
        except asyncpg.UniqueViolationError as exc:
            raise ValueError(
                "Пользователь с таким email уже существует"
            ) from exc

        user = User(**dict(row))
        await record_action(
            conn,
            action="update_profile",
            entity_type="user",
            entity_id=user.id,
            user_id=user.id,
            old_values={
                "full_name": old_row["full_name"],
                "email": old_row["email"]
            },
            new_values={
                "full_name": user.full_name,
                "email": user.email
            }
        )
        return user


async def change_password(
    pool: asyncpg.Pool,
    user_id: int,
    current_password: str,
    new_password: str
) -> None:
    """Обновить пароль атомарно, не записывая пароли в журнал."""
    if user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    if not 8 <= len(new_password) <= 128:
        raise ValueError("Новый пароль должен содержать от 8 до 128 символов")

    async with pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            "SELECT * FROM users WHERE id = $1 FOR UPDATE", user_id
        )

        if row is None or not row["is_active"]:
            raise ValueError("Пользователь не найден или заблокирован")

        valid_password = await asyncio.to_thread(
            hasher.verify, current_password, row["password_hash"]
        )
        if not valid_password:
            raise ValueError("Неверный текущий пароль")

        if current_password == new_password:
            raise ValueError("Новый пароль должен отличаться от текущего")

        password_hash = await asyncio.to_thread(hasher.hash, new_password)
        await conn.execute(
            "UPDATE users SET password_hash = $2 WHERE id = $1",
            user_id, password_hash
        )
        await record_action(
            conn,
            action="change_password",
            entity_type="user",
            entity_id=user_id,
            user_id=user_id
        )

async def _change_user_access(
    pool: asyncpg.Pool,
    admin_id: int,
    user_id: int,
    role: str | None = None,
    is_active: bool | None = None
) -> User:

    if admin_id <= 0 or user_id <= 0:
        raise ValueError("Некорректный ID пользователя")

    if role is not None and role not in ("reader", "librarian", "admin"):
        raise ValueError("Некорректная роль")

    async with pool.acquire() as conn:
        async with conn.transaction():

            await conn.execute(
                "SELECT pg_advisory_xact_lock(20261216)"
            )

            rows = await conn.fetch(
                """
                SELECT * FROM users
                WHERE id = ANY($1::INTEGER[])
                ORDER BY id
                FOR UPDATE
                """,
                [admin_id, user_id]
            )

            users = {row["id"]: row for row in rows}

            admin = users.get(admin_id)
            user = users.get(user_id)

            if admin is None or not admin["is_active"] or admin["role"] != "admin":
                raise ValueError("Недостаточно прав")

            if user is None:
                raise ValueError("Пользователь не найден")

            new_role = user["role"] if role is None else role

            new_active = user["is_active"] if is_active is None else is_active

            if user["role"] == "admin" and user["is_active"] and (new_role != "admin" or not new_active):
                another_admin = await conn.fetchval(
                    """
                    SELECT EXISTS(
                        SELECT 1 FROM users
                        WHERE role = 'admin'
                        AND is_active = TRUE
                        AND id != $1
                    )
                    """,
                    user_id
                )

                if not another_admin:
                    raise ValueError("Нельзя лишить прав последнего администратора")
                
            row = await conn.fetchrow(
                """
                UPDATE users
                SET role = $2, is_active = $3
                WHERE id = $1
                RETURNING *
                """,
                user_id,
                new_role,
                new_active
            )

            if not new_active or new_role != "reader":
                changed_reservations = await conn.fetch(
                    """
                    UPDATE reservations
                    SET status = CASE
                        WHEN expires_at <= clock_timestamp()
                            THEN 'expired'
                        ELSE 'cancelled'
                    END
                    WHERE user_id = $1
                    AND status = 'active'
                    RETURNING id, status
                    """,
                    user_id
                )

                reason = "Блокировка читателя" if not new_active else "Изменение роли читателя"
                for reservation in changed_reservations:
                    if reservation["status"] == "cancelled":
                        await record_action(
                            conn, action="auto_cancel_reservation", entity_type="reservation",
                            entity_id=reservation["id"], user_id=admin_id, details=reason,
                            old_values={"status": "active"}, new_values={"status": "cancelled"},
                        )

            if (
                user["role"] != new_role
                or user["is_active"] != new_active
            ):
                await record_action(
                    conn,
                    action="change_user_access",
                    entity_type="user",
                    entity_id=user_id,
                    user_id=admin_id,
                    old_values={
                        "role": user["role"],
                        "is_active": user["is_active"]
                    },
                    new_values={
                        "role": new_role,
                        "is_active": new_active
                    }
                )

            return User(**dict(row))


async def set_user_role(
    pool: asyncpg.Pool,
    admin_id: int,
    user_id: int,
    role: str
) -> User:

    return await _change_user_access(
        pool,
        admin_id,
        user_id,
        role=role
    )


async def set_user_active(
    pool: asyncpg.Pool,
    admin_id: int,
    user_id: int,
    is_active: bool
) -> User:

    return await _change_user_access(
        pool,
        admin_id,
        user_id,
        is_active=is_active
    )
