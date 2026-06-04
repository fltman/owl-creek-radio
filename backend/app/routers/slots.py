"""Schedule slots — list / one / manual gap-insert / delete / requeue.

Free-running ordering by ``seq`` (REAL). A manual insert with ``after_seq``
drops the new slot at the midpoint between ``after_seq`` and the next existing
seq (e.g. between 41 and 42 → 41.5), so no renumbering is needed.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..db import get_db
from ..models import Slot, SlotCreate

router = APIRouter()


def _decode_json_fields(d: dict[str, Any]) -> dict[str, Any]:
    for k in ("intent", "script", "composition_log"):
        v = d.get(k)
        if isinstance(v, str):
            try:
                d[k] = json.loads(v)
            except json.JSONDecodeError:
                pass  # leave raw string (e.g. plain script text)
    return d


def _row_to_slot(row: sqlite3.Row) -> Slot:
    return Slot(**_decode_json_fields(dict(row)))


@router.get("/slots", response_model=list[Slot])
def list_slots(
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: Optional[int] = Query(None),
    before_seq: Optional[float] = Query(None),
    after_seq: Optional[float] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[Slot]:
    where: list[str] = []
    params: list[Any] = []
    if status_filter:
        where.append("status=?")
        params.append(status_filter)
    if before_seq is not None:
        where.append("seq < ?")
        params.append(before_seq)
    if after_seq is not None:
        where.append("seq > ?")
        params.append(after_seq)

    if not where and limit is None:
        # default = active window: last 5 aired + all not-yet-aired
        aired = conn.execute(
            "SELECT * FROM schedule_slots WHERE status='aired' ORDER BY seq DESC LIMIT 5"
        ).fetchall()
        rest = conn.execute(
            "SELECT * FROM schedule_slots WHERE status!='aired' ORDER BY seq"
        ).fetchall()
        rows = sorted(
            list(aired) + list(rest), key=lambda r: r["seq"]
        )
        return [_row_to_slot(r) for r in rows]

    sql = "SELECT * FROM schedule_slots"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY seq"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_slot(r) for r in rows]


@router.get("/slots/{slot_id}", response_model=Slot)
def get_slot(slot_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Slot:
    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    if not row:
        raise HTTPException(404, "slot not found")
    return _row_to_slot(row)


def _gap_seq(conn: sqlite3.Connection, after_seq: Optional[float]) -> float:
    """Compute a seq that gap-inserts after ``after_seq`` (or appends at tail)."""
    if after_seq is None:
        row = conn.execute("SELECT MAX(seq) AS m FROM schedule_slots").fetchone()
        m = row["m"] if row else None
        return (float(m) + 1.0) if m is not None else 0.0
    nxt = conn.execute(
        "SELECT MIN(seq) AS n FROM schedule_slots WHERE seq > ?", (after_seq,)
    ).fetchone()
    n = nxt["n"] if nxt else None
    if n is None:
        return float(after_seq) + 1.0
    return (float(after_seq) + float(n)) / 2.0


@router.post("/slots", response_model=Slot, status_code=status.HTTP_201_CREATED)
def create_slot(body: SlotCreate, conn: sqlite3.Connection = Depends(get_db)) -> Slot:
    show = conn.execute("SELECT id FROM shows WHERE id=?", (body.show_id,)).fetchone()
    if not show:
        raise HTTPException(404, "show not found")

    seq = _gap_seq(conn, body.after_seq)
    intent = body.intent if body.intent is not None else {}
    if isinstance(intent, dict):
        intent.setdefault("manual", True)
    cur = conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status) "
        "VALUES (?,?,?,'planned')",
        (seq, body.show_id, json.dumps(intent, ensure_ascii=False)),
    )
    slot_id = int(cur.lastrowid)

    for rid in body.song_request_ids or []:
        conn.execute(
            "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) "
            "VALUES (?,?)",
            (slot_id, rid),
        )

    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    return _row_to_slot(row)


@router.delete("/slots/{slot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_slot(slot_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "slot not found")
    if row["status"] not in ("planned", "ready", "failed"):
        raise HTTPException(409, f"cannot delete slot in status {row['status']}")
    conn.execute("DELETE FROM schedule_slots WHERE id=?", (slot_id,))
    from fastapi import Response

    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/slots/{slot_id}/requeue", response_model=Slot)
def requeue_slot(slot_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Slot:
    row = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, "slot not found")
    if row["status"] not in ("failed", "ready"):
        raise HTTPException(409, f"cannot requeue slot in status {row['status']}")
    conn.execute(
        "UPDATE schedule_slots SET status='planned', error=NULL, "
        "audio_path=NULL, rendered_at=NULL WHERE id=?",
        (slot_id,),
    )
    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    return _row_to_slot(row)
