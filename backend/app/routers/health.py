"""GET /api/health → {ok, db, renderer, ffmpeg}."""

from __future__ import annotations

import sqlite3
import subprocess

from fastapi import APIRouter, Depends

from ..config import settings
from ..db import get_db
from ..models import HealthResponse
from ..services.render_worker import worker

router = APIRouter()


def _ffmpeg_ok() -> bool:
    try:
        proc = subprocess.run(
            [settings.FFMPEG_PATH, "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=5,
        )
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        return False


@router.get("/health", response_model=HealthResponse)
def health(conn: sqlite3.Connection = Depends(get_db)) -> HealthResponse:
    db_ok = True
    try:
        conn.execute("SELECT 1 FROM station_context WHERE id=1").fetchone()
    except Exception:  # noqa: BLE001
        db_ok = False
    ff = _ffmpeg_ok()
    renderer_ok = ff and db_ok
    return HealthResponse(
        ok=db_ok and ff,
        db=db_ok,
        renderer=renderer_ok or worker.running,
        ffmpeg=ff,
    )
