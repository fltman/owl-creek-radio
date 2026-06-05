"""Player / playhead — the browser drains the queue."""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response, status

from ..db import get_db
from ..models import (
    ComingUpItem,
    HistoryItem,
    NextSlot,
    NowPlaying,
    ProgressRequest,
    ProgressResponse,
)
from ..services import memory as mem
from ..services import night_phase, playout

router = APIRouter()


def _jload(value):
    """Decode a stored JSON column to its object, tolerating already-decoded/None."""
    if value is None or isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return None


@router.get("/night")
def night() -> dict:
    """The current in-world night phase (arc-of-the-night) for the player's
    atmosphere strip — the same phase the host is grounded in. Listener-facing:
    label + a fuzzy spoken time, no operator internals."""
    p = night_phase.current_phase()
    return {
        "key": p.key,
        "label": p.label,
        "time_phrase": night_phase.approx_time_phrase(),
    }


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
                slot_id=r["id"],
                seq=r["seq"],
                show_id=r.get("show_id"),
                show_name=r.get("show_name"),
                show_type=r.get("type"),
                status=r["status"],
                intent=intent,
                duration_sec=r.get("duration_sec"),
                music_track_id=r.get("music_track_id"),
                track_title=r.get("track_title"),
            )
        )
    return items


@router.get("/player/history", response_model=list[HistoryItem])
def history(
    limit: int = Query(20, ge=1, le=50),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[HistoryItem]:
    """Recently-aired segments (newest first) for the 'earlier tonight' / rewind
    feed. Read-only; never mutates the live playout_state. Each item carries the
    cached audio + enough show/track/script to replay and render its card, plus a
    host-voiced ``recap`` (preferring the station-memory recent-threads one-liner,
    else the deterministic heuristic recap)."""
    state = mem.read_state(conn)
    threads = state.get("recent_threads") or []
    recap_by_slot = {
        t.get("slot_id"): t.get("summary")
        for t in threads
        if isinstance(t, dict) and t.get("slot_id") is not None and t.get("summary")
    }

    items: list[HistoryItem] = []
    for r in playout.history(conn, limit=limit):
        intent = _jload(r.get("intent")) or {}
        script = _jload(r.get("script"))
        composition = _jload(r.get("composition_log"))
        recap = recap_by_slot.get(r["id"]) or mem._derive_recap(
            r["id"], r.get("show_type"), script, composition, intent
        )
        audio_path = r.get("audio_path")
        items.append(
            HistoryItem(
                slot_id=r["id"],
                seq=r["seq"],
                show_id=r.get("show_id"),
                show_name=r.get("show_name"),
                show_type=r.get("show_type"),
                intent=intent,
                script=script,
                audio_path=audio_path,
                audio_url=f"/media/{audio_path}" if audio_path else None,
                duration_sec=r.get("duration_sec"),
                music_track_id=r.get("music_track_id"),
                track_title=r.get("track_title"),
                track_mood=r.get("track_mood"),
                track_genre=r.get("track_genre"),
                aired_at=r.get("aired_at"),
                recap=recap,
            )
        )
    return items
