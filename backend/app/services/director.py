"""Program Director — free-running clock-wheel planner (docs/03).

Walks a fixed 12-slot clock wheel (docs/03 §1) by ``slot_index mod 12``,
resolving each wheel position to an enabled show of the matching role and
appending a ``planned`` slot at the tail (monotonic ``seq``). Furniture
positions (NEWS/WEATHER/COMMERCIAL/STATION_ID) degrade gracefully to MUSIC →
TALK when no enabled show fits, so planning never fails.

PHASE-2 spacing (docs/03 §2): a light anti-clumping layer sits on top of the
wheel so the tail *feels* programmed rather than mechanical —

  * never two TALK slots back-to-back (``MAX_CONSECUTIVE_TALK = 1``);
  * keep ≥ ``MIN_MUSIC_BETWEEN_TALK`` music between talk breaks;
  * NEWS/WEATHER not adjacent to each other or to a COMMERCIAL stopset.

A wheel position that violates spacing degrades toward MUSIC for that lap (it
still fires next lap). The Director can therefore ALWAYS append — in the worst
case a music_block, then a station_id — so it never returns nothing.

Fresh, unused tips are assigned to talk slots at plan time (bound via
slot_tips); the renderer also self-binds pending tips, so this is a light
pre-assignment that primes the script writer.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from ..config import settings
from ..enums import SHOW_TYPE_TO_ROLE

# docs/03 §1 — the 12-position clock wheel.
WHEEL: list[str] = [
    "STATION_ID",  # 0
    "MUSIC",       # 1
    "MUSIC",       # 2
    "TALK",        # 3
    "MUSIC",       # 4
    "NEWS",        # 5
    "MUSIC",       # 6
    "COMMERCIAL",  # 7
    "MUSIC",       # 8
    "TALK",        # 9
    "MUSIC",       # 10
    "WEATHER",     # 11
]

# Graceful degradation chains toward MUSIC (always available).
DEGRADE_CHAIN: dict[str, list[str]] = {
    "STATION_ID": ["STATION_ID", "TALK", "MUSIC"],
    "NEWS": ["NEWS", "TALK", "MUSIC"],
    "WEATHER": ["WEATHER", "TALK", "MUSIC"],
    "COMMERCIAL": ["COMMERCIAL", "MUSIC"],
    "TALK": ["TALK", "MUSIC"],
    "MUSIC": ["MUSIC", "TALK"],
}

ROLE_TO_TYPES: dict[str, list[str]] = {
    "STATION_ID": ["station_id"],
    "NEWS": ["news"],
    "WEATHER": ["weather"],
    "COMMERCIAL": ["commercial"],
    "TALK": ["talk"],
    "MUSIC": ["music_block"],
}

# Map a stored show type back to a wheel role (so we can read the tail's rhythm).
TYPE_TO_ROLE: dict[str, str] = {
    "station_id": "STATION_ID",
    "news": "NEWS",
    "weather": "WEATHER",
    "commercial": "COMMERCIAL",
    "talk": "TALK",
    "music_block": "MUSIC",
}

# docs/03 §2 — anti-clumping spacing rules (felt rhythm without a clock).
MAX_CONSECUTIVE_TALK = 1
MIN_MUSIC_BETWEEN_TALK = 2
# How many recent tail slots to inspect when judging spacing.
_SPACING_LOOKBACK = 4


def _enabled_shows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM shows WHERE enabled=1 ORDER BY id").fetchall()
    return [dict(r) for r in rows]


def _shows_for_role(shows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    types = ROLE_TO_TYPES.get(role, [])
    return [s for s in shows if s["type"] in types]


def _recent_tail_roles(conn: sqlite3.Connection, limit: int = _SPACING_LOOKBACK) -> list[str]:
    """Roles of the last ``limit`` slots by seq (any status), newest LAST.

    Reads each slot's stored intent ``wheel_role`` when present, else maps the
    show type back to a role. Used to judge talk/music spacing on the tail.
    """
    rows = conn.execute(
        "SELECT s.intent AS intent, sh.type AS type "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "ORDER BY s.seq DESC LIMIT ?",
        (limit,),
    ).fetchall()
    roles: list[str] = []
    for r in rows:  # rows are newest-first; reverse below
        role: Optional[str] = None
        intent = r["intent"]
        if isinstance(intent, str) and intent:
            try:
                role = (json.loads(intent) or {}).get("wheel_role")
            except json.JSONDecodeError:
                role = None
        if not role and r["type"]:
            role = TYPE_TO_ROLE.get(r["type"])
        if role:
            roles.append(role)
    roles.reverse()  # oldest-first → newest LAST
    return roles


def _spacing_ok(role: str, recent: list[str]) -> bool:
    """True if appending ``role`` next respects the anti-clumping rules.

    Only constrains roles that exist to constrain — MUSIC and STATION_ID are
    always allowed, which is what lets the degrade chain terminate.
    """
    if role == "TALK":
        # never two talk back-to-back …
        if recent and recent[-1] == "TALK":
            return False
        # … and keep ≥ MIN_MUSIC_BETWEEN_TALK music since the last talk.
        music_since_talk = 0
        for prev in reversed(recent):
            if prev == "TALK":
                break
            if prev == "MUSIC":
                music_since_talk += 1
        # If there was a recent talk in the window and not enough music since.
        if "TALK" in recent and music_since_talk < MIN_MUSIC_BETWEEN_TALK:
            return False
    if role in ("NEWS", "WEATHER"):
        # don't put news/weather next to each other or right after a stopset.
        if recent and recent[-1] in ("NEWS", "WEATHER", "COMMERCIAL"):
            return False
    return True


def _resolve_show(
    shows: list[dict[str, Any]], role: str, recent: list[str]
) -> tuple[Optional[dict[str, Any]], str]:
    """Pick a show for the wheel position, degrading on empty role OR spacing.

    Returns ``(show, resolved_role)``. Walks the degrade chain; a candidate role
    is only accepted when it both has an enabled show AND passes spacing. Music
    is always available and always passes, so this terminates with a real show
    whenever any show is enabled.
    """
    for fallback_role in DEGRADE_CHAIN.get(role, [role]):
        candidates = _shows_for_role(shows, fallback_role)
        if candidates and _spacing_ok(fallback_role, recent):
            return candidates[0], fallback_role
    # terminal fallback: any music show (ignoring spacing — music always OK),
    # then any enabled show at all so we never return nothing.
    music = _shows_for_role(shows, "MUSIC")
    if music:
        return music[0], "MUSIC"
    return (shows[0] if shows else None), role


def _tail_seq(conn: sqlite3.Connection) -> float:
    row = conn.execute("SELECT MAX(seq) AS m FROM schedule_slots").fetchone()
    m = row["m"] if row else None
    return float(m) if m is not None else -1.0


def _slot_index(conn: sqlite3.Connection) -> int:
    """Total slots ever emitted = total slot rows (free-running counter)."""
    row = conn.execute("SELECT COUNT(*) AS c FROM schedule_slots").fetchone()
    return int(row["c"]) if row else 0


def _planned_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM schedule_slots WHERE status='planned'"
    ).fetchone()
    return int(row["c"]) if row else 0


def _assign_tips_to_talk(conn: sqlite3.Connection, slot_id: int, limit: int = 3) -> list[int]:
    """Bind up to ``limit`` fresh pending tips to a talk slot."""
    rows = conn.execute(
        "SELECT id FROM tips WHERE status='pending' "
        "AND id NOT IN (SELECT tip_id FROM slot_tips) ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    ids = [int(r["id"]) for r in rows]
    for tid in ids:
        conn.execute(
            "INSERT OR IGNORE INTO slot_tips (slot_id, tip_id) VALUES (?,?)",
            (slot_id, tid),
        )
    return ids


def plan_next_slot(conn: sqlite3.Connection, shows: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Append one planned slot at the tail. Returns the new slot dict or None."""
    if not shows:
        return None
    idx = _slot_index(conn)
    wheel_role = WHEEL[idx % len(WHEEL)]
    recent = _recent_tail_roles(conn)
    show, resolved_role = _resolve_show(shows, wheel_role, recent)
    if show is None:
        return None

    seq = _tail_seq(conn) + 1.0
    intent: dict[str, Any] = {
        # The role actually used (after spacing/degradation) drives spacing for
        # the NEXT slot, so store the resolved role as wheel_role.
        "wheel_role": resolved_role,
        "wheel_position": wheel_role,
        "show_type": show["type"],
        "slot_index": idx,
    }
    cur = conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status) "
        "VALUES (?,?,?,'planned')",
        (seq, show["id"], json.dumps(intent, ensure_ascii=False)),
    )
    slot_id = int(cur.lastrowid)

    if show["type"] == "talk":
        tip_ids = _assign_tips_to_talk(conn, slot_id)
        if tip_ids:
            intent["tip_ids"] = tip_ids
            conn.execute(
                "UPDATE schedule_slots SET intent=? WHERE id=?",
                (json.dumps(intent, ensure_ascii=False), slot_id),
            )

    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    return dict(row)


def plan(
    conn: sqlite3.Connection, count: Optional[int] = None
) -> tuple[int, list[dict[str, Any]]]:
    """Append planned slots until the plan-ahead target is met.

    If ``count`` is given, append exactly that many. Otherwise top up to
    ``SCHEDULE_PLAN_AHEAD`` planned slots at the tail. Returns (appended, slots).
    """
    shows = _enabled_shows(conn)
    appended: list[dict[str, Any]] = []
    if not shows:
        return 0, []

    if count is not None:
        for _ in range(max(0, count)):
            s = plan_next_slot(conn, shows)
            if s:
                appended.append(s)
        return len(appended), appended

    target = settings.SCHEDULE_PLAN_AHEAD
    guard = 0
    while _planned_count(conn) < target and guard < target * 4:
        s = plan_next_slot(conn, shows)
        guard += 1
        if not s:
            break
        appended.append(s)
    return len(appended), appended


def planned_total(conn: sqlite3.Connection) -> int:
    return _planned_count(conn)


def clock_wheel_tail(conn: sqlite3.Connection, limit: int = 24) -> list[dict[str, Any]]:
    """Ordered tail (planned+rendering+ready) for the admin 'coming up' view."""
    rows = conn.execute(
        "SELECT s.*, sh.name AS show_name, sh.type AS show_type "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status IN ('planned','rendering','ready') "
        "ORDER BY s.seq LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
