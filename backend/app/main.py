from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError

from app.api.analysis import router as analysis_router
from app.api.dlna import router as dlna_router
from app.api.health import router as health_router
from app.api.effects import router as effects_router
from app.api.ingest import router as ingest_router
from app.api.library import router as library_router
from app.api.map import router as map_router
from app.api.media import router as media_router
from app.api.people import router as people_router
from app.api.search import router as search_router
from app.api.tv import router as tv_router
from app.api.deps import get_vector_store
from app.core.config import get_settings
from app.db.session import (
    Base,
    SessionLocal,
    engine,
    ensure_face_schema,
    ensure_sqlite_indexes,
    ensure_sqlite_schema,
)
from app.services.demo_seed import seed_demo_data
from app.services.dlna import DLNAManager
from app.services.previews import ensure_preview_cache_dir
from app.services.summary_store import (
    ensure_materialized_summary_schema,
    has_active_analysis_workers,
    materialized_summaries_need_bootstrap,
    prewarm_runtime_caches,
    rebuild_materialized_summaries,
    run_sqlite_analyze,
    run_sqlite_optimize,
)

logger = logging.getLogger(__name__)


def _is_transient_sqlite_lock(error: OperationalError) -> bool:
    return "database is locked" in str(error).lower()


def _should_run_sqlite_startup_maintenance(settings) -> bool:
    if not settings.database_url.startswith("sqlite:///"):
        return True
    database_path = Path(settings.database_url.removeprefix("sqlite:///")).expanduser()
    return not database_path.exists() or database_path.stat().st_size == 0


async def _background_sqlite_maintenance_loop(settings) -> None:
    last_optimize_at = monotonic()
    last_analyze_at = monotonic()
    interval_seconds = max(30, settings.summary_prewarm_interval_seconds)

    while True:
        await asyncio.sleep(interval_seconds)
        try:
            with SessionLocal() as db:
                if settings.summary_prewarm_enabled and has_active_analysis_workers(
                    db,
                    settings.analysis_claim_stale_minutes,
                ):
                    prewarm_runtime_caches(db)
        except OperationalError as exc:
            if not _is_transient_sqlite_lock(exc):
                logger.exception("Background prewarm failed")
            else:
                logger.warning("Skipping background prewarm because the database is locked: %s", exc)
        except Exception:
            logger.exception("Background prewarm failed")

        if settings.database_url.startswith("sqlite:///"):
            try:
                with engine.begin() as connection:
                    now = monotonic()
                    if now - last_optimize_at >= max(300, settings.sqlite_optimize_interval_seconds):
                        run_sqlite_optimize(connection)
                        last_optimize_at = now
                    if now - last_analyze_at >= max(1800, settings.sqlite_analyze_interval_seconds):
                        run_sqlite_analyze(connection)
                        last_analyze_at = now
            except OperationalError as exc:
                if not _is_transient_sqlite_lock(exc):
                    logger.exception("Background SQLite maintenance failed")
                else:
                    logger.warning("Skipping background SQLite maintenance because the database is locked: %s", exc)
            except Exception:
                logger.exception("Background SQLite maintenance failed")


async def _background_startup_map_prewarm() -> None:
    await asyncio.sleep(2)
    try:
        def _run_prewarm() -> None:
            with SessionLocal() as db:
                prewarm_runtime_caches(db, include_map=True)

        await asyncio.to_thread(_run_prewarm)
    except OperationalError as exc:
        if not _is_transient_sqlite_lock(exc):
            logger.exception("Background startup atlas prewarm failed")
        else:
            logger.warning("Skipping startup atlas prewarm because the database is locked: %s", exc)
    except Exception:
        logger.exception("Background startup atlas prewarm failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    ensure_preview_cache_dir(settings)
    if settings.auth_enabled:
        # Public-mode sessions cannot be carried by DLNA devices.
        settings = settings.model_copy(update={"dlna_enabled": False})
    dlna_manager = DLNAManager(settings)
    if _should_run_sqlite_startup_maintenance(settings):
        Base.metadata.create_all(bind=engine)
        try:
            ensure_sqlite_schema()
            ensure_sqlite_indexes()
        except OperationalError as exc:
            if not _is_transient_sqlite_lock(exc):
                raise
            logger.warning("Skipping SQLite startup maintenance because the database is locked: %s", exc)
    else:
        logger.info("Skipping SQLite startup maintenance for existing database %s", settings.database_url)
    try:
        ensure_face_schema()
    except OperationalError as exc:
        if not _is_transient_sqlite_lock(exc):
            raise
        logger.warning("Skipping face schema setup because the database is locked: %s", exc)
    try:
        ensure_sqlite_indexes()
        if settings.materialized_summary_enabled and settings.database_url.startswith("sqlite:///"):
            with engine.begin() as connection:
                ensure_materialized_summary_schema(connection)
                if materialized_summaries_need_bootstrap(connection):
                    logger.info("Bootstrapping materialized media summaries")
                    rebuild_materialized_summaries(connection)
                run_sqlite_optimize(connection)
    except OperationalError as exc:
        if not _is_transient_sqlite_lock(exc):
            raise
        logger.warning("Skipping SQLite summary bootstrap because the database is locked: %s", exc)
    vector_store = get_vector_store()
    vector_store.ensure_collections(settings.embedding_dimensions)
    with SessionLocal() as db:
        if settings.seed_demo_data:
            seed_demo_data(db, settings)
        if vector_store.is_available():
            # Do not perform full-library vector upserts during startup.
            # This can stall normal-profile boot on large libraries and makes
            # the API appear hung. Vector sync should happen incrementally
            # during ingestion/analysis workflows.
            logger.info("Vector store available; skipping full startup vector backfill")
    dlna_manager.start()
    maintenance_task = None
    startup_map_prewarm_task = None
    if settings.database_url.startswith("sqlite:///") and (
        settings.summary_prewarm_enabled or settings.sqlite_optimize_interval_seconds > 0
    ):
        maintenance_task = asyncio.create_task(_background_sqlite_maintenance_loop(settings))
    if settings.database_url.startswith("sqlite:///") and settings.summary_prewarm_enabled:
        startup_map_prewarm_task = asyncio.create_task(_background_startup_map_prewarm())
    yield
    if startup_map_prewarm_task is not None:
        startup_map_prewarm_task.cancel()
        try:
            await startup_map_prewarm_task
        except asyncio.CancelledError:
            pass
    if maintenance_task is not None:
        maintenance_task.cancel()
        try:
            await maintenance_task
        except asyncio.CancelledError:
            pass
    dlna_manager.stop()


def build_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    allow_all_origins = "*" in settings.backend_cors_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if allow_all_origins else settings.backend_cors_origins,
        allow_credentials=not allow_all_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def frontend_cache_policy(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/_next/static/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif not path.startswith(settings.api_prefix) and response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(effects_router, prefix=settings.api_prefix)
    app.include_router(analysis_router, prefix=settings.api_prefix)
    app.include_router(dlna_router)
    app.include_router(ingest_router, prefix=settings.api_prefix)
    app.include_router(library_router, prefix=settings.api_prefix)
    app.include_router(map_router, prefix=settings.api_prefix)
    app.include_router(media_router, prefix=settings.api_prefix)
    app.include_router(people_router, prefix=settings.api_prefix)
    app.include_router(search_router, prefix=settings.api_prefix)
    app.include_router(tv_router, prefix=settings.api_prefix)

    from app.core.auth import install_auth
    install_auth(app, settings)

    static_frontend_dir = Path(settings.static_frontend_dir).expanduser() if settings.static_frontend_dir else None
    if static_frontend_dir and static_frontend_dir.exists():
        @app.get("/tv", include_in_schema=False)
        @app.get("/tv/", include_in_schema=False)
        def tv_root():
            tv_page = static_frontend_dir / "tv.html"
            return FileResponse(
                tv_page if tv_page.exists() else static_frontend_dir / "index.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
            )

        app.mount("/", StaticFiles(directory=static_frontend_dir, html=True), name="frontend")
    else:
        @app.get("/")
        def root():
            return {"name": settings.app_name, "docs": "/docs", "api": settings.api_prefix}

    return app


app = build_app()
