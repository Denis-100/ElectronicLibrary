from fastapi import APIRouter, Request, HTTPException, Response
from pydantic import BaseModel

import secrets
from app.modules.users import (
    register_user, authenticate_user, get_user, update_user, change_password
)
from app.modules.action_logs import record_action


router = APIRouter(prefix="/api/auth", tags=["Авторизация"])


class RegisterRequest(BaseModel):
    full_name: str
    email: str
    password: str

class LoginRequest(BaseModel):
    email: str
    password: str

class ProfileUpdateRequest(BaseModel):
    full_name: str
    email: str
    current_password: str | None = None


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


def invalidate_user_sessions(request: Request, user_id: int) -> None:
    """Закрыть все сессии аккаунта в используемом хранилище сессий."""
    sessions = request.app.state.sessions
    for token, owner_id in list(sessions.items()):
        if owner_id == user_id:
            sessions.pop(token, None)


def public_user(user):
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active
    }

@router.post("/register", status_code=201)
async def register(request: Request, data: RegisterRequest):
    pool = request.app.state.pool

    try:
        user = await register_user(pool, data.full_name, data.email, data.password)

    except ValueError as e:

        await record_action(
            pool,
            action="register",
            entity_type="user",
            entity_id=None,
            user_id=None,
            result="failure",
            details="Регистрация отклонена"
        )

        raise HTTPException(400, detail=str(e))

    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role
    }

@router.post("/login")
async def login(
    request: Request,
    response: Response,
    data: LoginRequest
):
    pool = request.app.state.pool

    try:
        user = await authenticate_user(
            pool,
            data.email,
            data.password
        )

    except ValueError as e:
        await record_action(
            pool,
            action="login",
            entity_type="user",
            entity_id=None,
            user_id=None,
            result="failure",
            details="Неудачная попытка входа"
        )

        raise HTTPException(401, detail=str(e))

    await record_action(
        pool,
        action="login",
        entity_type="user",
        entity_id=user.id,
        user_id=user.id
    )

    old_token = request.cookies.get("session")

    if old_token:
        request.app.state.sessions.pop(old_token, None)

    token = secrets.token_urlsafe(32)

    request.app.state.sessions[token] = user.id

    response.set_cookie(
        key="session",
        value=token,
        httponly=True,
        samesite="strict"
    )

    return {
        "id": user.id,
        "full_name": user.full_name,
        "role": user.role
    }


async def get_current_user(request: Request):

    token = request.cookies.get("session")

    if not token:
        raise HTTPException(401, "Необходимо войти в аккаунт")

    user_id = request.app.state.sessions.get(token)

    if user_id is None:
        raise HTTPException(401, "Сессия недействительна")

    user = await get_user(
        request.app.state.pool,
        user_id
    )

    if user is None or not user.is_active:
        request.app.state.sessions.pop(token, None)

        raise HTTPException(401, "Пользователь недоступен")

    return user


@router.get("/me")
async def me(request: Request):

    user = await get_current_user(request)

    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "role": user.role
    }


@router.put("/me")
async def edit_profile(request: Request, data: ProfileUpdateRequest):
    user = await get_current_user(request)
    try:
        updated = await update_user(
            request.app.state.pool, user.id, data.full_name,
            data.email, current_password=data.current_password
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

    return public_user(updated)


@router.post("/change-password")
async def update_password(
    request: Request,
    response: Response,
    data: PasswordChangeRequest
):
    user = await get_current_user(request)
    try:
        await change_password(
            request.app.state.pool,
            user.id,
            data.current_password,
            data.new_password
        )
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc

    invalidate_user_sessions(request, user.id)
    response.delete_cookie("session")
    return {"message": "Пароль изменён. Войдите снова."}


@router.post("/logout")
async def logout(request: Request, response: Response):

    token = request.cookies.get("session")

    if token:
        user_id = request.app.state.sessions.get(token)

        if user_id is not None:

            user = await get_user(
                request.app.state.pool,
                user_id
            )

            if user is not None:
                await record_action(
                    request.app.state.pool,
                    action="logout",
                    entity_type="user",
                    entity_id=user.id,
                    user_id=user.id
                )

        request.app.state.sessions.pop(token, None)

    response.delete_cookie("session")

    return {"message": "Вы вышли из аккаунта"}

async def require_reader(request: Request):
    user = await get_current_user(request)

    if user.role != "reader":
        raise HTTPException(403, "Доступ только для читателей")

    return user


async def require_staff(request: Request):
    user = await get_current_user(request)

    if user.role not in ("librarian", "admin"):
        raise HTTPException(403, "Недостаточно прав")

    return user

async def require_admin(request: Request):
    user = await get_current_user(request)
    if user.role != "admin":
        raise HTTPException(403, "Доступ только для администратора")
    return user


async def require_archive_staff(request: Request, action: str, book_id: int):
    user = await get_current_user(request)
    if user.role not in ("librarian", "admin"):
        await record_action(
            request.app.state.pool, action, "book", book_id, user.id,
            result="failure", details="Недостаточно прав",
        )
        raise HTTPException(403, "Недостаточно прав")
    return user
