"""Owl Creek Radio (KOWL) — FastAPI application entrypoint.

Boots with ``uvicorn app.main:app`` from the ``backend/`` directory:
  - on startup: init_db (idempotent) + seed if empty + (optional) render worker;
  - CORS from CORS_ORIGINS;
  - StaticFiles mounted at /media (HTTP Range supported natively by Starlette so
    the browser <audio> can seek/resume);
  - every router included under the /api prefix.
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import settings
from .db import connect
from .init_db import init_db
from .routers import (
    callers,
    director,
    evergreens,
    health,
    hotline,
    memory,
    music,
    player,
    render,
    shows,
    slots,
    song_requests,
    station_context,
    tips,
)
from .services.render_worker import worker

ROUTERS = [
    health.router,
    station_context.router,
    shows.router,
    slots.router,
    director.router,
    render.router,
    player.router,
    tips.router,
    song_requests.router,
    music.router,
    memory.router,
    hotline.router,
    evergreens.router,
    callers.router,
]


def _ensure_fallback_bed() -> None:
    """Guarantee the evergreen gap-fallback bed exists on disk.

    The player loops this bed whenever the render buffer underruns, so it must
    always be present for the never-gap guarantee to hold. If the configured
    ``MEDIA_DIR/<FALLBACK_BED_PATH>`` is missing we synthesize it with ffmpeg
    (zero API cost) via ``scripts/make_beds.py``. ``scripts/`` lives at the repo
    root, so we add it to ``sys.path`` the same way ``_seed_if_empty`` does.
    """
    if settings.fallback_bed_abspath.exists():
        return
    import sys

    from .config import REPO_ROOT

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    from scripts.make_beds import ensure_fallback_bed  # type: ignore

    ensure_fallback_bed()


def _seed_if_empty() -> None:
    """If no shows exist yet, run the demo seed (Owl Creek identity + 6 shows).

    ``scripts/`` lives at the repo root (one level above ``backend/``); when the
    app is launched from ``backend/`` that path isn't importable by default, so
    we add it to ``sys.path`` before importing the seeder.
    """
    import sys

    from .config import REPO_ROOT

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    conn = connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS c FROM shows").fetchone()
        if row and row["c"] == 0:
            from scripts.seed_demo import seed  # type: ignore

            seed(conn)
    finally:
        conn.close()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Startup
    init_db()
    try:
        _seed_if_empty()
    except Exception as exc:  # noqa: BLE001 — never let seeding crash boot
        import logging

        logging.getLogger("uvicorn.error").warning("seed_if_empty failed: %s", exc)
    try:
        _ensure_fallback_bed()
    except Exception as exc:  # noqa: BLE001 — never let bed gen crash boot
        import logging

        logging.getLogger("uvicorn.error").warning("ensure_fallback_bed failed: %s", exc)
    if settings.RENDER_WORKER_ENABLED:
        await worker.start()
    try:
        yield
    finally:
        # Shutdown
        await worker.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Owl Creek Radio (KOWL) — API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Ensure the media dir exists before mounting (StaticFiles checks at mount).
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    app.mount(
        "/media",
        StaticFiles(directory=str(settings.media_dir)),
        name="media",
    )

    for r in ROUTERS:
        app.include_router(r, prefix="/api")

    @app.get("/")
    def root() -> dict:
        return {
            "station": "Owl Creek Radio (KOWL 99.3)",
            "slogan": "The signal that keeps you company after the lights go out.",
            "api": "/api",
            "media": "/media",
            "docs": "/docs",
        }

    return app


app = create_app()
