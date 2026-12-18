from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse

from app.core import db
from app.core.config import get_settings
from app.core.errors import ApiError, register_error_handlers
from app.core.jobs import JobScheduler
from app.core.loader import discover_job_specs, discover_router_modules

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DIST_DIR = PACKAGE_ROOT / "web" / "dist"


def _setup_spa(app: FastAPI, dist_dir: Path) -> None:
    if not dist_dir.is_dir():
        return
    dist_root = dist_dir.resolve()
    index_file = dist_root / "index.html"

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            raise ApiError("NOT_FOUND", "없는 경로입니다")
        parts = [part for part in full_path.split("/") if part]
        if any(part.startswith(".") for part in parts):
            raise ApiError("NOT_FOUND", "없는 경로입니다")
        if parts and parts[0] in {"docs", "data", "server"}:
            raise ApiError("NOT_FOUND", "없는 경로입니다")

        candidate = (dist_root / full_path).resolve()
        if candidate.is_relative_to(dist_root) and candidate.is_file():
            return FileResponse(candidate)
        last_part = parts[-1] if parts else ""
        if "." in last_part:
            raise ApiError("NOT_FOUND", "없는 경로입니다")
        if index_file.is_file():
            return FileResponse(index_file)
        raise ApiError("NOT_FOUND", "없는 경로입니다")


def create_app(*, enable_jobs: bool = True, dist_dir: Path | None = None) -> FastAPI:
    get_settings()  # fail fast on missing required configuration; never print values
    job_specs = discover_job_specs()
    scheduler = JobScheduler()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        if enable_jobs:
            scheduler.start(job_specs)
        try:
            yield
        finally:
            if enable_jobs:
                scheduler.stop()

    application = FastAPI(title="걸음으로 잇는 돌봄 API", lifespan=lifespan)
    register_error_handlers(application)

    for router in discover_router_modules():
        application.include_router(router, prefix="/api/v1")

    @application.get("/api/v1/health")
    def health(conn=Depends(db.get_conn)):
        conn.execute("SELECT 1").fetchone()
        return {"ok": True, "db": True}

    _setup_spa(application, dist_dir if dist_dir is not None else DEFAULT_DIST_DIR)
    return application


app = create_app()
