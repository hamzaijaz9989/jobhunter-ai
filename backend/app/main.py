"""JobHunter AI backend entrypoint.

Run (via launcher): python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (applications_api, companies_api, intelligence_api, jobs_api, profile_api, resumes_api,
                     settings_api, system)
from app.config import PROJECT_ROOT, get_settings
from app.core.engine import engine
from app.core.logs import activity, configure_logging
from app.core.security import SecurityMiddleware, get_api_token
from app.db import init_engine, run_migrations

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


@asynccontextmanager
def _resort_inbox() -> None:
    from app.db import session_scope
    from app.services.inbox import resort_stored
    try:
        with session_scope() as db:
            if (n := resort_stored(db)):
                activity(f"Inbox: {n} e-mail(s) re-sorted with the improved rules (labels only)")
    except Exception as e:  # noqa: BLE001 - never block startup for this
        activity(f"Inbox re-sort skipped: {e}")


async def lifespan(_app: FastAPI):
    s = get_settings()
    from app.core.security import assert_local_bind
    assert_local_bind(s.host, s.allow_network)
    configure_logging()
    run_migrations()
    init_engine()
    get_api_token()
    jobs_api.seed_sources()
    companies_api.link_existing()
    applications_api.startup()
    _resort_inbox()
    from app.services import capture_hotkey
    capture_hotkey.startup()
    activity("Backend online (engine idle until START)", data={"host": s.host, "port": s.port})
    try:
        yield
    finally:
        # Laptop shutdown / Ctrl+C / launcher STOP: never leave work unrecorded
        if engine.state == "running":
            await engine.stop("backend shutdown")
        from app.services.browser import browser

        browser().shutdown()
        capture_hotkey.listener.stop()
        activity("Backend offline")


def create_app() -> FastAPI:
    app = FastAPI(title="JobHunter AI", version="1.2.0", lifespan=lifespan,
                  description="Local-first AI job hunting system. All endpoints are loopback-only.")
    app.add_middleware(SecurityMiddleware)
    app.include_router(system.router)
    app.include_router(settings_api.router)
    app.include_router(profile_api.router)
    app.include_router(resumes_api.router)
    app.include_router(jobs_api.router)
    app.include_router(companies_api.router)
    app.include_router(applications_api.router)
    app.include_router(intelligence_api.router)

    if FRONTEND_DIST.exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "not found"}, status_code=404)
            candidate = (FRONTEND_DIST / full_path).resolve()
            if full_path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")
    return app


app = create_app()
