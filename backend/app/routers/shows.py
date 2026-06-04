"""Shows — full CRUD. JSON columns (voices, data_sources) stored as TEXT."""

from __future__ import annotations

import json
import sqlite3
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from ..db import get_db
from ..models import Show, ShowCreate, ShowUpdate

router = APIRouter()


def _row_to_show(row: sqlite3.Row) -> Show:
    d = dict(row)
    d["voices"] = json.loads(d.get("voices") or "[]")
    d["data_sources"] = json.loads(d.get("data_sources") or "[]")
    d["enabled"] = bool(d.get("enabled"))
    return Show(**d)


@router.get("/shows", response_model=list[Show])
def list_shows(
    enabled: Optional[bool] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[Show]:
    if enabled is None:
        rows = conn.execute("SELECT * FROM shows ORDER BY id").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM shows WHERE enabled=? ORDER BY id", (1 if enabled else 0,)
        ).fetchall()
    return [_row_to_show(r) for r in rows]


@router.post("/shows", response_model=Show, status_code=status.HTTP_201_CREATED)
def create_show(body: ShowCreate, conn: sqlite3.Connection = Depends(get_db)) -> Show:
    cur = conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, data_sources, cadence, "
        "duration_sec, music_mood, enabled) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            body.name,
            body.type.value,
            json.dumps([v for v in body.voices]),
            body.prompt,
            json.dumps([d.value for d in body.data_sources]),
            body.cadence,
            body.duration_sec,
            body.music_mood,
            1 if body.enabled else 0,
        ),
    )
    row = conn.execute("SELECT * FROM shows WHERE id=?", (cur.lastrowid,)).fetchone()
    return _row_to_show(row)


@router.get("/shows/{show_id}", response_model=Show)
def get_show(show_id: int, conn: sqlite3.Connection = Depends(get_db)) -> Show:
    row = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if not row:
        raise HTTPException(404, "show not found")
    return _row_to_show(row)


@router.put("/shows/{show_id}", response_model=Show)
def update_show(
    show_id: int, body: ShowUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> Show:
    row = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if not row:
        raise HTTPException(404, "show not found")
    fields = body.model_dump(exclude_unset=True)
    sets: list[str] = []
    params: list = []
    for k, v in fields.items():
        if k == "type" and v is not None:
            v = v.value if hasattr(v, "value") else v
        elif k == "voices" and v is not None:
            v = json.dumps([x for x in v])
        elif k == "data_sources" and v is not None:
            v = json.dumps([x.value if hasattr(x, "value") else x for x in v])
        elif k == "enabled" and v is not None:
            v = 1 if v else 0
        sets.append(f"{k}=?")
        params.append(v)
    if sets:
        params.append(show_id)
        conn.execute(
            f"UPDATE shows SET {', '.join(sets)}, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            params,
        )
    row = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    return _row_to_show(row)


@router.delete("/shows/{show_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_show(
    show_id: int,
    hard: bool = Query(False),
    conn: sqlite3.Connection = Depends(get_db),
) -> Response:
    row = conn.execute("SELECT id FROM shows WHERE id=?", (show_id,)).fetchone()
    if not row:
        raise HTTPException(404, "show not found")

    aired = conn.execute(
        "SELECT COUNT(*) AS c FROM schedule_slots WHERE show_id=? AND status='aired'",
        (show_id,),
    ).fetchone()["c"]
    if aired and hard:
        raise HTTPException(409, "show referenced by an aired slot; cannot hard-delete")

    non_aired = conn.execute(
        "SELECT COUNT(*) AS c FROM schedule_slots "
        "WHERE show_id=? AND status!='aired'",
        (show_id,),
    ).fetchone()["c"]

    if hard and not aired:
        conn.execute("DELETE FROM shows WHERE id=?", (show_id,))
    elif non_aired or aired:
        # soft-delete (disable) when referenced by any slot
        conn.execute(
            "UPDATE shows SET enabled=0, "
            "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (show_id,),
        )
    else:
        conn.execute("DELETE FROM shows WHERE id=?", (show_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
