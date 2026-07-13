from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.db import init_db
from app.routers import connection, oauth


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_settings()  # fail fast on missing env
    init_db()
    yield


app = FastAPI(
    title="PostHog Connect POC",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(oauth.router)
app.include_router(connection.router)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True}
