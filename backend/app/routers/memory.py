"""Station memory — GET/PUT doc, POST/GET events."""

from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, Query

from ..db import get_db
from ..models import MemoryDoc, MemoryEvent, MemoryEventCreate, MemoryUpdate
from ..services import memory as mem

router = APIRouter()


@router.get("/memory", response_model=MemoryDoc)
def get_memory(conn: sqlite3.Connection = Depends(get_db)) -> MemoryDoc:
    state = mem.read_state(conn)
    row = conn.execute("SELECT updated_at FROM station_memory WHERE id=1").fetchone()
    events = [MemoryEvent(**e) for e in mem.recent_events(conn, limit=20)]
    return MemoryDoc(
        state=state,
        updated_at=row["updated_at"] if row else None,
        recent_events=events,
    )


@router.put("/memory", response_model=MemoryDoc)
def put_memory(
    body: MemoryUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> MemoryDoc:
    mem.merge_state(conn, body.state)
    return get_memory(conn)


@router.post("/memory/events", response_model=MemoryEvent, status_code=201)
def add_event(
    body: MemoryEventCreate, conn: sqlite3.Connection = Depends(get_db)
) -> MemoryEvent:
    event_id = mem.append_event(
        conn, body.kind, summary=body.summary, slot_id=body.slot_id, data=body.data
    )
    row = conn.execute(
        "SELECT id, kind, slot_id, summary, data, created_at "
        "FROM station_memory_events WHERE id=?",
        (event_id,),
    ).fetchone()
    d = dict(row)
    import json

    d["data"] = json.loads(d.get("data") or "{}")
    return MemoryEvent(**d)


@router.get("/memory/events", response_model=list[MemoryEvent])
def list_events(
    kind: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[MemoryEvent]:
    events = mem.recent_events(conn, limit=limit)
    if kind:
        events = [e for e in events if e["kind"] == kind]
    return [MemoryEvent(**e) for e in events]
