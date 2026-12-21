"""Administrator-only UI endpoints; all data is server-generated."""

import asyncio

import asyncpg

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from app.modules.backups import BackupError
from app.modules.maintenance import MaintenanceBusy, write_session_stamp
from app.routes.auth import require_admin

router = APIRouter(prefix="/api/admin/backups", tags=["Резервные копии"])


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool


def store_for(request: Request):
    store = getattr(request.app.state, "backup_store", None)
    if store is None:
        raise HTTPException(503, "Резервное копирование недоступно.")
    return store


ERROR_MESSAGES = {
    "backup_not_found": "Резервная копия не найдена в этом режиме.",
    "backup_corrupt": "Копия повреждена или не прошла проверку целостности.",
    "backup_incompatible": "Копия несовместима с текущей базой и её схемой.",
    "backup_incompatible_locale": "Параметры локали копии несовместимы с этой базой.",
    "backup_no_active_admin": "В проверяемых данных нет активного администратора.",
    "backup_scope_invalid": "Недопустимый режим или база для резервного копирования.",
    "backup_target_mismatch": "Подключение к PostgreSQL не совпадает с базой запущенного приложения.",
    "backup_storage_unavailable": "Каталог копий недоступен или небезопасен.",
    "backup_tools_unavailable": "Не найдены утилиты PostgreSQL. Укажите PG_BIN_DIR в локальных настройках.",
    "backup_tools_incompatible": "Версия pg_dump или pg_restore не совпадает с основной версией сервера PostgreSQL.",
    "backup_command_interrupted": "Проверка или создание копии прерваны. Текущая база не заменена.",
    "backup_command_failed": "Создание или проверка копии не выполнены. Текущая база не заменена.",
    "restore_result_unknown": "Результат восстановления не подтверждён. Новые записи заблокированы.",
    "backup_safety_failed": "Не удалось создать или проверить страховочную копию. Текущая база не заменена.",
    "backup_credentials_invalid": "Недопустимый формат локальных параметров подключения к PostgreSQL.",
    "backup_database_unavailable": "Нет доступа к PostgreSQL для операции с копией.",
}


def failed(exc: BackupError):
    if exc.unknown:
        detail = ERROR_MESSAGES["restore_result_unknown"]
    else:
        detail = ERROR_MESSAGES.get(exc.code, "Операция с резервной копией не выполнена.")
    if exc.safety_id:
        detail += " Код страховочной копии: " + exc.safety_id
    system_codes = {"backup_storage_unavailable", "backup_tools_unavailable", "backup_tools_incompatible",
                    "backup_credentials_invalid", "backup_database_unavailable"}
    status = 503 if exc.unknown or exc.code in system_codes else 409
    return JSONResponse(
        {"detail": detail, "safety_backup_id": exc.safety_id},
        status_code=status, headers={"Cache-Control": "no-store"},
    )


@router.get("")
async def list_copies(request: Request, response: Response):
    await require_admin(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"backups": await store_for(request).list()}
    except BackupError as exc:
        return failed(exc)
    except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
        code = "backup_database_unavailable" if isinstance(exc, (asyncpg.PostgresError, TimeoutError)) else "backup_storage_unavailable"
        return failed(BackupError(code))


@router.post("", status_code=201)
async def create_copy(request: Request, response: Response):
    user = await require_admin(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"backup": await store_for(request).create(user.id)}
    except BackupError as exc:
        return failed(exc)
    except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
        code = "backup_database_unavailable" if isinstance(exc, (asyncpg.PostgresError, TimeoutError)) else "backup_storage_unavailable"
        return failed(BackupError(code))


@router.post("/{backup_id}/verify")
async def verify_copy(request: Request, response: Response, backup_id: str):
    user = await require_admin(request)
    response.headers["Cache-Control"] = "no-store"
    try:
        return {"backup": await store_for(request).verify(backup_id, user.id)}
    except BackupError as exc:
        return failed(exc)
    except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
        code = "backup_database_unavailable" if isinstance(exc, (asyncpg.PostgresError, TimeoutError)) else "backup_storage_unavailable"
        return failed(BackupError(code))


async def invalidate_sessions(state) -> None:
    state.sessions.clear()
    if hasattr(state, "book_import_previews"):
        state.book_import_previews.clear()
    if hasattr(state.sessions, "sync"):
        state.sessions.sync()
        if state.session_stamp_path is not None:
            write_session_stamp(state.session_stamp_path, await state.backup_store.last_completed_restore())


@router.post("/{backup_id}/restore")
async def restore_copy(request: Request, response: Response, backup_id: str, data: RestoreRequest):
    state = request.app.state
    gate = getattr(state, "maintenance_gate", None)
    if gate is None:
        await require_admin(request)
        raise HTTPException(503, "Восстановление недоступно.")
    try:
        async with gate.request():
            await require_admin(request)
            if not data.confirmed:
                raise HTTPException(422, "Подтвердите восстановление.")
    except MaintenanceBusy:
        return gate.reject()

    async def perform():
        try:
            async with gate.restore():
                current_admin = await require_admin(request)
                try:
                    result = await store_for(request).restore(backup_id, current_admin.id)
                except BackupError as exc:
                    if exc.unknown:
                        gate.recovery = True
                        await invalidate_sessions(state)
                    return failed(exc)
                except (OSError, asyncpg.PostgresError, TimeoutError):
                    # An unexpected failure requires independent proof that
                    # the durable journal contains no pending target restore.
                    try:
                        gate.recovery = await state.backup_store.requires_recovery()
                    except Exception:
                        gate.recovery = True
                    if gate.recovery:
                        await invalidate_sessions(state)
                        return gate.reject()
                    return failed(BackupError("backup_database_unavailable"))

                # No old cached prepared plan or authorized session is allowed
                # across restored data, including a cached preview of a CSV.
                try:
                    await invalidate_sessions(state)
                    await state.pool.expire_connections()
                    async with state.pool.acquire() as conn:
                        if await conn.fetchval("SELECT 1") != 1:
                            raise RuntimeError("Проверка подключения не пройдена.")
                except Exception:
                    gate.recovery = True
                    return gate.reject()
                response.headers["Cache-Control"] = "no-store"
                response.delete_cookie("session")
                return {
                    "message": "Данные восстановлены. Войдите в систему заново.",
                    "safety_backup_id": result["safety_id"],
                }
        except MaintenanceBusy:
            return gate.reject()

    # Don't allow a lost client connection to leave the gate reopened during
    # a running pg_restore. The engine also journals ambiguous outcomes.
    task = asyncio.create_task(perform())
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
