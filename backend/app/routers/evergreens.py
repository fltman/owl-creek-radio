"""Evergreens pool — read-only inspection of the gap-filler announcements.

The pool is *built by a script* (``scripts/make_evergreens.py``), not an endpoint,
so the (one-time, paid) LLM+TTS generation cost stays explicit and out of the
request path. These endpoints just expose the pool + its rotation state (status,
play_count, last_played_at) for the admin "filler" view and for tests.
"""

from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from ..db import get_db
from ..models import Evergreen
from ..services import evergreens as evergreens_service

router = APIRouter()


@router.get("/evergreens", response_model=list[Evergreen])
def list_evergreens(
    status: Optional[str] = Query(None, description="filter by status"),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[Evergreen]:
    rows = evergreens_service.list_evergreens(conn, status=status)
    return [Evergreen(**r) for r in rows]


@router.get("/evergreens/{evergreen_id}", response_model=Evergreen)
def get_evergreen(
    evergreen_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> Evergreen:
    row = evergreens_service.get_evergreen(conn, evergreen_id)
    if not row:
        raise HTTPException(404, "evergreen not found")
    return Evergreen(**row)
