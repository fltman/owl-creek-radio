"""Player / playhead — the browser drains the queue."""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status

from ..db import get_db
from ..models import (
    ComingUpItem,
    NextSlot,
    NowPlaying,
    ProgressRequest,
    ProgressResponse,
)
from ..services import playout

router = APIRouter()


@router.get("/player/now-playing")
def now_playing(conn: sqlite3.Connection = Depends(get_db)):
    payload = playout.now_playing(conn)
    if payload is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    script = payload.get("script")
    if isinstance(script, str):
        try:
            payload["script"] = json.loads(script)
        except json.JSONDecodeError:
            pass
    return NowPlaying(**payload)


@router.get("/player/next", response_model=NextSlot)
def next_slot(
    finished_slot_id: Optional[int] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
) -> NextSlot:
    payload = playout.advance(conn, finished_slot_id)
    return NextSlot(**payload)


@router.post("/player/progress", response_model=ProgressResponse)
def progress(
    body: ProgressRequest, conn: sqlite3.Connection = Depends(get_db)
) -> ProgressResponse:
    result = playout.record_progress(conn, body.slot_id, body.offset_sec, body.playing)
    return ProgressResponse(**result)


@router.get("/player/coming-up", response_model=list[ComingUpItem])
def coming_up(
    limit: int = Query(5, ge=1, le=50),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[ComingUpItem]:
    rows = playout.coming_up(conn, limit=limit)
    items: list[ComingUpItem] = []
    for r in rows:
        intent = r.get("intent")
        if isinstance(intent, str):
            try:
                intent = json.loads(intent)
            except json.JSONDecodeError:
                pass
        items.append(
            ComingUpItem(
                id=r["id"],
                seq=r["seq"],
                show_id=r.get("show_id"),
                show_name=r.get("show_name"),
                type=r.get("type"),
                status=r["status"],
                intent=intent,
                duration_sec=r.get("duration_sec"),
            )
        )
    return items
