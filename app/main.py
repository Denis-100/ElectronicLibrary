import uvicorn
from contextlib import asynccontextmanager

from app.database import create_pool
from app.routes.catalog import router as catalog_router
from app.routes.auth import router as auth_router

from fastapi import FastAPI, Request
from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await create_pool()
    app.state.sessions = {}

    try:
        yield
    finally:
        await app.state.pool.close()


app = FastAPI(title="Электронная библиотека", lifespan=lifespan)
app.include_router(catalog_router)
app.include_router(auth_router)

BASE_DIR = Path(__file__).resolve().parent.parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "frontend" / "static"), name="static")

@app.get("/")
async def root():
    return FileResponse(BASE_DIR / "frontend" / "index.html")

@app.get("/staff")
async def staff_page():
    return FileResponse(BASE_DIR / "frontend" / "staff.html")

@app.get("/api/health")
async def health(request: Request):
    pool = request.app.state.pool

    async with pool.acquire() as conn:
        result = await conn.fetchval("SELECT 1")

    return {"database": result == 1}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)