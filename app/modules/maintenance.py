"""Drain database-backed HTTP activity before the selected destructive action."""

import asyncio
from contextlib import asynccontextmanager
import re
from pathlib import Path

from fastapi.responses import JSONResponse

RESTORE_ROUTE = re.compile(r"^/api/admin/backups/[^/]+/restore$")
MAINTENANCE_MESSAGE = "База временно недоступна на время восстановления."
RECOVERY_MESSAGE = "Результат восстановления не подтверждён. Изменения заблокированы; обратитесь к администратору."


def write_session_stamp(path: Path, stamp: str | None) -> None:
    temporary = path.with_suffix(".pending")
    temporary.write_text(stamp or "", encoding="utf-8")
    temporary.replace(path)


class MaintenanceBusy(Exception):
    pass


class MaintenanceGate:
    def __init__(self) -> None:
        self.active = 0
        self.exclusive = False
        self.recovery = False
        self.drained = asyncio.Event()
        self.drained.set()

    @asynccontextmanager
    async def request(self):
        if self.exclusive or self.recovery:
            raise MaintenanceBusy()
        self.active += 1
        self.drained.clear()
        try:
            yield
        finally:
            self.active -= 1
            if self.active == 0:
                self.drained.set()

    @asynccontextmanager
    async def restore(self):
        if self.exclusive or self.recovery:
            raise MaintenanceBusy()
        self.exclusive = True
        try:
            await self.drained.wait()
            yield
        finally:
            self.exclusive = False

    def reject(self):
        message = RECOVERY_MESSAGE if self.recovery else MAINTENANCE_MESSAGE
        return JSONResponse({"detail": message}, status_code=503,
                            headers={"Retry-After": "5", "Cache-Control": "no-store"})


class DatabaseMaintenanceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/"):
            return await self.app(scope, receive, send)
        # The restore route must release its own normal authorization slot
        # before it can drain the others. It explicitly acquires both gates.
        if scope.get("method") == "POST" and RESTORE_ROUTE.fullmatch(path):
            return await self.app(scope, receive, send)
        gate = getattr(scope["app"].state, "maintenance_gate", None)
        if gate is None:  # Existing module tests can use an injected test pool.
            return await self.app(scope, receive, send)
        if gate.exclusive or gate.recovery:
            return await gate.reject()(scope, receive, send)
        async with gate.request():
            return await self.app(scope, receive, send)
