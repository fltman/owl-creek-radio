"""Render queue — status, tick, force-render one slot, start/stop worker."""

from __future__ import annotations

import asyncio
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, status

from ..config import settings
from ..db import get_db
from ..models import (
    BufferHealth,
    PlayheadInfo,
    RenderStatus,
    RenderWorkerRequest,
)
from ..services import playout, renderer
from ..services.render_worker import worker

router = APIRouter()


# Below this many seconds of ready audio ahead of the playhead, flag gap_risk so
# the dashboard can warn before the stream actually underruns.
GAP_RISK_SECONDS = 30.0


@router.get("/render/status", response_model=RenderStatus)
def render_status(conn: sqlite3.Connection = Depends(get_db)) -> RenderStatus:
    counts = {r: 0 for r in ("planned", "rendering", "ready", "aired", "failed")}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS c FROM schedule_slots GROUP BY status"
    ).fetchall():
        counts[row["status"]] = row["c"]

    state = playout.get_playout_state(conn)
    cur_seq = state.get("current_seq")
    # Buffer health is measured AHEAD of the playhead — that's the audio that
    # actually protects against a gap. ``ready_count`` here is ready-ahead too,
    # so it agrees with ``ready_seconds`` and ``gap_risk``.
    ready_ahead = playout.ready_ahead_seconds(conn, cur_seq)
    ready_ahead_n = playout.ready_ahead_count(conn, cur_seq)

    buffer = BufferHealth(
        ready_count=ready_ahead_n,
        ready_seconds=ready_ahead,
        target_seconds=settings.RENDER_BUFFER_SECONDS,
        planned_count=counts["planned"],
        rendering_count=counts["rendering"],
    )
    playhead = PlayheadInfo(
        current_slot_id=state.get("current_slot_id"),
        current_seq=cur_seq,
        offset_sec=state.get("offset_sec", 0.0),
        ready_ahead_seconds=ready_ahead,
    )
    # Gap risk: we're about to run dry (ready audio ahead below the safety
    # threshold) and nothing is queued to bridge it once the current item ends.
    gap_risk = ready_ahead < GAP_RISK_SECONDS and ready_ahead_n == 0
    return RenderStatus(
        worker_running=worker.running,
        current_render_slot_id=worker.current_slot_id,
        buffer=buffer,
        playhead=playhead,
        gap_risk=gap_risk,
        last_error=worker.last_error,
    )


@router.post("/render/tick", status_code=status.HTTP_202_ACCEPTED)
def render_tick(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Render the oldest planned slot now (tests/cron)."""
    row = conn.execute(
        "SELECT id FROM schedule_slots WHERE status='planned' ORDER BY seq LIMIT 1"
    ).fetchone()
    if not row:
        return {"rendered": None, "detail": "no planned slots"}
    slot_id = int(row["id"])
    try:
        renderer.render_slot_sync(conn, slot_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"render failed for slot {slot_id}: {exc}")
    return {"rendered": slot_id}


@router.post("/render/slot/{slot_id}", status_code=status.HTTP_202_ACCEPTED)
def render_one(slot_id: int, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Force-render one slot, jumping the queue."""
    row = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "slot not found")
    if row["status"] == "rendering":
        raise HTTPException(409, "slot already rendering")
    try:
        renderer.render_slot_sync(conn, slot_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"render failed: {exc}")
    return {"rendered": slot_id}


@router.post("/render/worker")
async def set_worker(body: RenderWorkerRequest) -> dict:
    if body.running:
        await worker.start()
    else:
        await worker.stop()
    return {"worker_running": worker.running}
