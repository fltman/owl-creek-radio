"""Caller lookup — find every tip / shoutout / song-request a caller left, and
which slot it aired in.

``GET /api/callers?name=anders`` searches ``tips`` (by caller_name) and
``song_requests`` (by caller_name OR dedication) with a case-insensitive
substring match, joining each to the slot it was used in (``used_in_slot_id`` →
``schedule_slots`` for the seq/aired_at + the show name). Read-only.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Query

from ..db import get_db

router = APIRouter()


def _key(item: dict[str, Any]) -> str:
    # Newest first: prefer when it aired, else when it was left.
    return str(item.get("aired_at") or item.get("created_at") or "")


@router.get("/callers")
def caller_lookup(
    name: str = Query(..., min_length=1, description="caller name (substring, case-insensitive)"),
    conn: sqlite3.Connection = Depends(get_db),
) -> dict:
    like = f"%{name.strip()}%"
    items: list[dict[str, Any]] = []

    # Tips + shoutouts (a 'shoutout' is a tip whose topic is 'shoutout').
    for r in conn.execute(
        "SELECT t.id, t.topic, t.text, t.caller_name, t.status, t.used_in_slot_id, "
        "t.created_at, s.seq AS slot_seq, s.status AS slot_status, s.aired_at, "
        "sh.name AS show_name "
        "FROM tips t "
        "LEFT JOIN schedule_slots s ON s.id=t.used_in_slot_id "
        "LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE t.caller_name LIKE ?",
        (like,),
    ).fetchall():
        d = dict(r)
        is_shoutout = (d.get("topic") or "").strip().lower() == "shoutout"
        items.append(
            {
                "kind": "shoutout" if is_shoutout else "tip",
                "caller_name": d.get("caller_name"),
                "text": d.get("text"),
                "topic": d.get("topic"),
                "status": d.get("status"),
                "slot_id": d.get("used_in_slot_id"),
                "slot_seq": d.get("slot_seq"),
                "slot_status": d.get("slot_status"),
                "show_name": d.get("show_name"),
                "aired_at": d.get("aired_at"),
                "created_at": d.get("created_at"),
            }
        )

    # Song requests / dedications (match the caller OR who it was dedicated to).
    for r in conn.execute(
        "SELECT sr.id, sr.description, sr.title, sr.caller_name, sr.dedication, "
        "sr.status, sr.used_in_slot_id, sr.created_at, s.seq AS slot_seq, "
        "s.status AS slot_status, s.aired_at, sh.name AS show_name "
        "FROM song_requests sr "
        "LEFT JOIN schedule_slots s ON s.id=sr.used_in_slot_id "
        "LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE sr.caller_name LIKE ? OR sr.dedication LIKE ?",
        (like, like),
    ).fetchall():
        d = dict(r)
        items.append(
            {
                "kind": "song_request",
                "caller_name": d.get("caller_name") or d.get("dedication"),
                "text": d.get("title") or d.get("description"),
                "topic": None,
                "status": d.get("status"),
                "slot_id": d.get("used_in_slot_id"),
                "slot_seq": d.get("slot_seq"),
                "slot_status": d.get("slot_status"),
                "show_name": d.get("show_name"),
                "aired_at": d.get("aired_at"),
                "created_at": d.get("created_at"),
            }
        )

    items.sort(key=_key, reverse=True)
    aired = sum(1 for i in items if i["slot_id"] is not None)
    return {"caller": name, "count": len(items), "aired_count": aired, "items": items}
