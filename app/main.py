import os
import shelve
from contextlib import ExitStack

import uvicorn
from contextlib import asynccontextmanager

from app.bootstrap import application_database, get_app_mode, get_target_database
from app.modules.backups import BackupStore
from app.modules.maintenance import DatabaseMaintenanceMiddleware, MaintenanceGate, write_session_stamp
from app.routes.backups import router as backups_router
from app.routes.catalog import router as catalog_router
from app.routes.book_import import router as book_import_router
from app.routes.bulk_books import router as bulk_books_router
from app.routes.auth import router as auth_router
from app.routes.analytics import router as analytics_router
from app.routes.action_logs import router as logs_router
from app.routes.users import router as users_router
from app.routes.personal import router as personal_router
from app.routes.library import router as library_router
from app.routes.loans import router as loans_router
from app.routes.notifications import router as notifications_router

from fastapi import FastAPI, Request
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

@asynccontextmanager
async def lifespan(app: FastAPI):
    persist_sessions = os.getenv("DEV_PERSIST_SESSIONS", "false").strip().lower() == "true"
    if persist_sessions and get_app_mode() != "demo":
        raise RuntimeError("DEV_PERSIST_SESSIONS разрешён только в APP_MODE=demo")

    mode = get_app_mode()
    store = BackupStore(mode, get_target_database(mode))
    async def require_known_restore_state():
        if await store.requires_recovery():
            raise RuntimeError("Результат предыдущего восстановления не подтверждён. Запуск заблокирован.")

    await require_known_restore_state()
    gate = MaintenanceGate()

    def lost_guard(_):
        gate.recovery = True

    async def validate_under_lease(conn):
        await require_known_restore_state()
        await store.bind_target(conn)

    async with application_database(
        on_guard_loss=lost_guard, before_schema=validate_under_lease,
    ) as (pool, mode, database_name):
        app.state.pool, app.state.mode, app.state.database_name = pool, mode, database_name
        app.state.maintenance_gate = gate
        app.state.backup_store = store
        app.state.book_import_previews = {}
        app.state.session_stamp_path = None
        print(f"Режим: {mode} | База: {database_name}")
        try:
            with ExitStack() as stack:
                if persist_sessions:
                    session_dir = BASE_DIR / ".dev-sessions" / "demo" / database_name
                    session_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
                    sessions = stack.enter_context(shelve.open(str(session_dir / "sessions")))
                    stamp = await store.last_completed_restore()
                    marker = session_dir / "restore-stamp"
                    old_stamp = (marker.read_text(encoding="utf-8") or None) if marker.exists() else None
                    if old_stamp != stamp:
                        sessions.clear()
                        sessions.sync()
                        write_session_stamp(marker, stamp)
                    app.state.session_stamp_path = marker
                    app.state.sessions = sessions
                    print("DEV: сохранение сессий включено")
                else:
                    app.state.sessions = {}
                yield
        finally:
            app.state.maintenance_gate = None
            app.state.backup_store = None


app = FastAPI(title="Электронная библиотека", lifespan=lifespan)
app.add_middleware(DatabaseMaintenanceMiddleware)
app.include_router(library_router)
app.include_router(backups_router)
app.include_router(book_import_router)
app.include_router(bulk_books_router)
app.include_router(catalog_router)
app.include_router(auth_router)
app.include_router(analytics_router)
app.include_router(logs_router)
app.include_router(users_router)
app.include_router(personal_router)
app.include_router(loans_router)
app.include_router(notifications_router)


BASE_DIR = Path(__file__).resolve().parent.parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "frontend" / "static"), name="static")


def frontend_page(filename: str) -> FileResponse:
    # A cached page must be checked before using it with a newer asset bundle.
    return FileResponse(BASE_DIR / "frontend" / filename, headers={"Cache-Control": "no-cache"})


@app.get("/")
async def root():
    return frontend_page("index.html")

@app.get("/profile")
async def profile_page():
    return frontend_page("profile.html")


@app.get("/staff")
async def staff_page():
    return frontend_page("staff.html")

@app.get("/analytics")
async def analytics_page():
    return frontend_page("analytics.html")

@app.get("/logs")
async def logs_page():
    return frontend_page("logs.html")

@app.get("/users")
async def users_page():
    return frontend_page("users.html")


@app.get("/backups")
async def backups_page():
    return frontend_page("backups.html")


@app.get("/api/health")
async def health(request: Request):
    pool = request.app.state.pool

    async with pool.acquire() as conn:
        result = await conn.fetchval("SELECT 1")

    return {"database": result == 1}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
