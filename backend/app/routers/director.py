"""Program Director — POST /director/plan, GET /director/clock-wheel."""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends

from ..db import get_db
from ..models import DirectorPlanRequest, DirectorPlanResponse, Slot
from ..services import director, night_phase

router = APIRouter()


def _row_to_slot(row) -> Slot:
    d = dict(row)
    for k in ("intent", "script", "composition_log"):
        v = d.get(k)
        if isinstance(v, str):
            try:
                d[k] = json.loads(v)
            except json.JSONDecodeError:
                pass
    return Slot(**d)


@router.post("/director/plan", response_model=DirectorPlanResponse)
def plan(
    body: DirectorPlanRequest | None = None,
    conn: sqlite3.Connection = Depends(get_db),
) -> DirectorPlanResponse:
    count = body.count if body else None
    # Bend the batch's pacing to the real time of night (arc-of-the-night).
    appended, slots = director.plan(conn, count=count, phase=night_phase.current_phase())
    return DirectorPlanResponse(
        appended=appended,
        planned_total=director.planned_total(conn),
        slots=[Slot(**_slot_dict(s)) for s in slots],
    )


def _slot_dict(s: dict) -> dict:
    d = dict(s)
    for k in ("intent", "script", "composition_log"):
        v = d.get(k)
        if isinstance(v, str):
            try:
                d[k] = json.loads(v)
            except json.JSONDecodeError:
                pass
    return d


@router.get("/director/clock-wheel")
def clock_wheel(conn: sqlite3.Connection = Depends(get_db)) -> dict:
    tail = director.clock_wheel_tail(conn)
    return {
        "wheel": director.WHEEL,
        "tail": [_slot_dict(s) for s in tail],
    }
