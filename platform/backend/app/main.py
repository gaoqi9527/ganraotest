"""FastAPI application entry point."""

import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

from app.config import load_yaml_config
from app.runtime_paths import frontend_dist_dir
from app.models import create_tables
from app.models import SessionLocal
from app.services.lab_resume import reset_all_stale_running_tasks
from app.services.periodic_export import run_periodic_export_loop
from app.api import api_router

# Import driver modules to trigger @register decorators
import app.instruments.drivers.callbox.cmw500  # noqa: F401
import app.instruments.drivers.callbox.mt8821c  # noqa: F401


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    db = SessionLocal()
    try:
        n = reset_all_stale_running_tasks(db)
        if n:
            import logging
            logging.getLogger(__name__).info(
                "Phase4 startup: reset %d stale running task(s) to partial/pending", n
            )
    finally:
        db.close()
    export_stop_event = asyncio.Event()
    export_task = asyncio.create_task(
        run_periodic_export_loop(export_stop_event),
        name="desense-periodic-excel-export",
    )
    try:
        yield
    finally:
        export_stop_event.set()
        await export_task


app = FastAPI(
    title="Desense Test Tool (EMC APK)",
    version="0.2.0",
    description="PC 中控台 · 手机控制走 com.emc.testtool ADB 广播",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")


@app.get("/api/health")
async def api_health():
    """运行健康检查与版本标识，用于前端确认服务是否为最新实例。"""
    phase_summary: dict[str, str] = {}
    try:
        ps = load_yaml_config("phase_status.yaml")
        for name, meta in (ps.get("phases") or {}).items():
            if isinstance(meta, dict) and meta.get("status"):
                phase_summary[str(name)] = str(meta["status"])
    except Exception:
        pass
    return {
        "status": "ok",
        "service": "desense-platform-backend",
        "version": app.version,
        "build_marker": "phase4-data-layer-v2-reconnect",
        "phases": phase_summary,
    }

frontend_dist = frontend_dist_dir()
if frontend_dist.is_dir() and (frontend_dist / "index.html").is_file():
    assets_dir = frontend_dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    async def spa_index():
        return FileResponse(frontend_dist / "index.html")

    @app.get("/{full_path:path}")
    async def spa_fallback(full_path: str):
        # React Router 深链（如 /lab、/config）回退到 index.html
        if full_path.startswith("api/"):
            return HTMLResponse("Not Found", status_code=404)
        candidate = frontend_dist / full_path
        if candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(frontend_dist / "index.html")
else:
    @app.get("/")
    async def _frontend_missing():
        return HTMLResponse(
            "<h2>Desense Platform</h2>"
            "<p>前端未构建。请在 <code>platform/frontend</code> 执行 "
            "<code>npm install && npm run build</code>，或运行 "
            "<code>scripts/start_desense_platform.ps1</code>（会自动构建）。</p>"
            "<p>API 文档: <a href='/docs'>/docs</a></p>",
            status_code=503,
        )
