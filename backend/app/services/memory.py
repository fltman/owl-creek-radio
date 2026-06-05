"""Station memory: continuity doc + append-only event log.

The renderer reads a compact digest of memory on every script gen; the post-air
hook appends events and merges state after a segment airs (docs/03 §7).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

MAX_THREAD_WINDOW = 12
MAX_EVENTS_IN_DIGEST = 10


def read_state(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT state FROM station_memory WHERE id=1").fetchone()
    if not row:
        return {}
    try:
        return json.loads(row["state"] or "{}")
    except json.JSONDecodeError:
        return {}


def write_state(conn: sqlite3.Connection, state: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE station_memory SET state=?, "
        "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=1",
        (json.dumps(state, ensure_ascii=False),),
    )


def merge_state(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    """Shallow-merge ``patch`` into the stored state and persist."""
    state = read_state(conn)
    state.update(patch)
    write_state(conn, state)
    return state


def append_event(
    conn: sqlite3.Connection,
    kind: str,
    summary: str | None = None,
    slot_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO station_memory_events (kind, slot_id, summary, data) "
        "VALUES (?,?,?,?)",
        (kind, slot_id, summary, json.dumps(data or {}, ensure_ascii=False)),
    )
    return int(cur.lastrowid)


def recent_events(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, kind, slot_id, summary, data, created_at "
        "FROM station_memory_events ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except json.JSONDecodeError:
            d["data"] = {}
        out.append(d)
    return out


def build_digest(conn: sqlite3.Connection) -> str:
    """A short human-readable continuity digest for the writer prompt."""
    state = read_state(conn)
    events = recent_events(conn, limit=MAX_EVENTS_IN_DIGEST)
    lines: list[str] = []

    callers = state.get("callers")
    if callers:
        lines.append("Recent callers: " + ", ".join(sorted(callers)))
    bits = state.get("running_bits")
    if bits:
        descs = [b.get("description", "") for b in bits if isinstance(b, dict)]
        if descs:
            lines.append("Running bits: " + "; ".join(d for d in descs if d))
    threads = state.get("recent_threads")
    if threads:
        recent = threads[-5:]
        lines.append(
            "Recent segments: "
            + " | ".join(t.get("summary", "") for t in recent if isinstance(t, dict))
        )

    if events:
        lines.append("Latest on-air moments:")
        for e in reversed(events):  # oldest of the recent first
            if e.get("summary"):
                lines.append(f"  - [{e['kind']}] {e['summary']}")

    return "\n".join(lines).strip()


def _load_json(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return None


def post_air_hook(
    conn: sqlite3.Connection,
    slot: dict[str, Any],
) -> None:
    """Update memory after a segment airs (docs/03 §7 write path).

    Records an ``aired`` event, rolls the recent-threads window, marks any
    tips/song-requests bound to the slot as consumed, and — the continuity
    guarantee — settles the debts the Director surfaced into this slot's intent:

      * callers whose shoutout this slot aired get ``shoutout_owed`` cleared and
        their ``last_heard_slot`` advanced (a promised shoutout can't evaporate);
      * a recurring bit used in this slot resets its ``last_used_slot`` so the
        bit lands again at a felt rhythm;
      * any callers named in the rendered ``render_summary``/script update their
        ``last_heard_slot`` too.

    Only happens AFTER air (never at plan time) so fallback-bridged or re-planned
    content never pollutes memory.
    """
    slot_id = slot["id"]
    script = _load_json(slot.get("script"))
    intent = _load_json(slot.get("intent")) or {}
    title = ""
    summary_extra = ""
    callers_in_script: list[str] = []
    if isinstance(script, dict):
        title = script.get("segment_title") or ""
        summary_extra = script.get("summary") or ""
        rs = script.get("render_summary")
        if isinstance(rs, dict):
            summary_extra = rs.get("summary") or summary_extra
            c = rs.get("callers")
            if isinstance(c, list):
                callers_in_script = [str(x) for x in c if x]

    summary = title or summary_extra or f"slot {slot_id} aired"
    append_event(conn, "aired", summary=summary, slot_id=slot_id)

    state = read_state(conn)
    slot_index = slot.get("seq")

    # --- settle owed shoutouts surfaced into this slot's intent (docs/03 §7) ---
    callers = state.setdefault("callers", {})
    owed = intent.get("callbacks") if isinstance(intent, dict) else None
    aired_callers = set(callers_in_script)
    if isinstance(owed, list):
        aired_callers.update(str(x) for x in owed if x)
    for name in aired_callers:
        c = callers.get(name)
        if not isinstance(c, dict):
            c = {} if c in (None, True) else (c if isinstance(c, dict) else {})
            callers[name] = c
        c["shoutout_owed"] = False
        c["last_heard_slot"] = slot_index

    # --- reset a recurring bit used in this slot ---
    bit = intent.get("recurring_bit") if isinstance(intent, dict) else None
    if isinstance(bit, dict) and bit.get("id") is not None:
        bits = state.get("running_bits") or []
        for b in bits:
            if isinstance(b, dict) and b.get("id") == bit["id"]:
                b["last_used_slot"] = slot_index
                break

    # --- roll the recent-threads window ---
    threads = state.setdefault("recent_threads", [])
    threads.append({"summary": summary, "slot_id": slot_id, "seq": slot.get("seq")})
    if len(threads) > MAX_THREAD_WINDOW:
        del threads[:-MAX_THREAD_WINDOW]
    write_state(conn, state)

    # Mark tips/requests bound to this slot.
    conn.execute(
        "UPDATE tips SET status='used', used_in_slot_id=? "
        "WHERE id IN (SELECT tip_id FROM slot_tips WHERE slot_id=?) AND status!='used'",
        (slot_id, slot_id),
    )
    conn.execute(
        "UPDATE song_requests SET status='aired', used_in_slot_id=? "
        "WHERE id IN (SELECT song_request_id FROM slot_song_requests WHERE slot_id=?) "
        "AND status!='aired'",
        (slot_id, slot_id),
    )
