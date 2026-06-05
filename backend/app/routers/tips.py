"""Tips — CRUD + manual intake."""

from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from ..db import get_db
from ..models import Tip, TipCreate, TipUpdate
from ..services import director

router = APIRouter()


def _row_to_tip(row: sqlite3.Row) -> Tip:
    return Tip(**dict(row))


@router.get("/tips", response_model=list[Tip])
def list_tips(
    status_filter: Optional[str] = Query(None, alias="status"),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[Tip]:
    if status_filter:
        rows = conn.execute(
            "SELECT * FROM tips WHERE status=? ORDER BY id DESC", (status_filter,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM tips ORDER BY id DESC").fetchall()
    return [_row_to_tip(r) for r in rows]


@router.post("/tips", response_model=Tip, status_code=status.HTTP_201_CREATED)
def create_tip(body: TipCreate, conn: sqlite3.Connection = Depends(get_db)) -> Tip:
    cur = conn.execute(
        "INSERT INTO tips (topic, text, caller_name, conversation_id) VALUES (?,?,?,?)",
        (body.topic, body.text, body.caller_name, body.conversation_id),
    )
    # docs/03 §4 — inject the fresh tip into the nearest PLANNED talk slot.
    director.inject_tip(conn, int(cur.lastrowid))
    row = conn.execute("SELECT * FROM tips WHERE id=?", (cur.lastrowid,)).fetchone()
    return _row_to_tip(row)


@router.get("/tips/{tip_id}", response_model=Tip)
def get_tip(tip_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Tip:
    row = conn.execute("SELECT * FROM tips WHERE id=?", (tip_id,)).fetchone()
    if not row:
        raise HTTPException(404, "tip not found")
    return _row_to_tip(row)


@router.put("/tips/{tip_id}", response_model=Tip)
def update_tip(
    tip_id: int, body: TipUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> Tip:
    row = conn.execute("SELECT id FROM tips WHERE id=?", (tip_id,)).fetchone()
    if not row:
        raise HTTPException(404, "tip not found")
    fields = body.model_dump(exclude_unset=True)
    if fields:
        cols = ", ".join(f"{k}=?" for k in fields)
        conn.execute(
            f"UPDATE tips SET {cols} WHERE id=?", list(fields.values()) + [tip_id]
        )
    row = conn.execute("SELECT * FROM tips WHERE id=?", (tip_id,)).fetchone()
    return _row_to_tip(row)


@router.delete("/tips/{tip_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_tip(tip_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT id FROM tips WHERE id=?", (tip_id,)).fetchone()
    if not row:
        raise HTTPException(404, "tip not found")
    conn.execute("DELETE FROM tips WHERE id=?", (tip_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
