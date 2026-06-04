"""Station context singleton — GET / PUT (partial update)."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..models import StationContext, StationContextUpdate

router = APIRouter()


def _read(conn: sqlite3.Connection) -> dict:
    row = conn.execute("SELECT * FROM station_context WHERE id=1").fetchone()
    if not row:
        conn.execute("INSERT INTO station_context (id) VALUES (1)")
        row = conn.execute("SELECT * FROM station_context WHERE id=1").fetchone()
    return dict(row)


@router.get("/station-context", response_model=StationContext)
def get_station_context(conn: sqlite3.Connection = Depends(get_db)) -> StationContext:
    return StationContext(**_read(conn))


@router.put("/station-context", response_model=StationContext)
def update_station_context(
    body: StationContextUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> StationContext:
    _read(conn)  # ensure row exists
    fields = body.model_dump(exclude_unset=True)
    if fields:
        cols = ", ".join(f"{k}=?" for k in fields)
        params = list(fields.values())
        conn.execute(
            f"UPDATE station_context SET {cols}, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=1",
            params,
        )
    return StationContext(**_read(conn))
