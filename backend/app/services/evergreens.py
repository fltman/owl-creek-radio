"""Evergreen filler — rung 2 of the 3-rung gap ladder (PLAN.md §3.5).

A pool of short, pre-rendered, in-world Glassfall community announcements voiced
by the station. When the render buffer underruns and no real slot is ``ready``,
the player bridges the gap with the *least-recently-played* evergreen instead of
the plain ambient bed — keeping a gap feeling like radio, not error. They are
built once in batch (``scripts/make_evergreens.py``), reused forever, and rotated
so they don't repeat. Playing one costs nothing and, exactly like the bed, never
consumes/airs a real slot or advances ``seq``.

The gap ladder, in order:
    1. ready real slot               (services/playout.advance)
    2. least-recently-played evergreen  (``pick_and_bump`` here)   ← this module
    3. ambient Fog Roll bed          (services/playout.fallback_payload)

This module owns only the evergreen rung; ``playout`` wires it into ``/player/next``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional

from ..config import settings

# Stable negative id space for evergreen fallbacks so they never collide with
# real slot ids (>0) or the ambient bed (-1). The player only needs a stable,
# distinguishable handle; ``evergreen_id`` carries the true row id.
BED_FALLBACK_ID = -1
EVERGREEN_ID_OFFSET = -1000  # payload id = EVERGREEN_ID_OFFSET - evergreen_row_id

# How many characters of the announcement to surface as a now-playing caption.
SCRIPT_EXCERPT_CHARS = 160


def _media_url(rel_path: Optional[str]) -> Optional[str]:
    if not rel_path:
        return None
    return f"/media/{rel_path.lstrip('/')}"


def _script_excerpt(script: Optional[str]) -> Optional[str]:
    if not script:
        return None
    text = " ".join(script.split())
    if len(text) <= SCRIPT_EXCERPT_CHARS:
        return text
    return text[: SCRIPT_EXCERPT_CHARS - 1].rstrip() + "…"


def payload_id_for(evergreen_id: int) -> int:
    """Map an evergreen row id to its stable negative payload id."""
    return EVERGREEN_ID_OFFSET - evergreen_id


# ---------------------------------------------------------------------------
# Read / list (API + gap path)
# ---------------------------------------------------------------------------


def _to_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["audio_url"] = _media_url(d.get("audio_path"))
    return d


def list_evergreens(
    conn: sqlite3.Connection, status: Optional[str] = None
) -> list[dict[str, Any]]:
    """All evergreens (optionally filtered by status), newest first."""
    if status:
        rows = conn.execute(
            "SELECT * FROM evergreens WHERE status=? ORDER BY id DESC", (status,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM evergreens ORDER BY id DESC").fetchall()
    return [_to_dict(r) for r in rows]


def get_evergreen(conn: sqlite3.Connection, evergreen_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM evergreens WHERE id=?", (evergreen_id,)
    ).fetchone()
    return _to_dict(row) if row else None


def get_by_topic(conn: sqlite3.Connection, topic: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM evergreens WHERE topic=? ORDER BY id LIMIT 1", (topic,)
    ).fetchone()
    return _to_dict(row) if row else None


def ready_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM evergreens WHERE status='ready' AND audio_path IS NOT NULL"
    ).fetchone()
    return int(row["c"]) if row else 0


# ---------------------------------------------------------------------------
# Gap rung: pick least-recently-played + bump
# ---------------------------------------------------------------------------


def _least_recently_played(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """The next evergreen to air: ready, with audio, rotated LRP.

    Order: never-played first (``last_played_at`` NULL), then oldest play time,
    then fewest plays, then lowest id (a stable deterministic tiebreak so the
    rotation is reproducible in tests).
    """
    row = conn.execute(
        "SELECT * FROM evergreens "
        "WHERE status='ready' AND audio_path IS NOT NULL "
        "ORDER BY last_played_at IS NOT NULL, last_played_at, play_count, id "
        "LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def _evergreen_payload(ev: dict[str, Any]) -> dict[str, Any]:
    """Shape a chosen evergreen into a NextSlot-compatible fallback payload."""
    rel = ev.get("audio_path")
    abspath: Optional[Path] = (settings.media_dir / rel) if rel else None
    have_file = bool(abspath and abspath.exists())
    return {
        "slot_id": payload_id_for(ev["id"]),
        "seq": None,
        "show_id": None,
        "audio_path": rel if have_file else None,
        "audio_url": _media_url(rel) if have_file else None,
        "duration_sec": ev.get("duration_sec"),
        "is_fallback": True,
        "fallback_kind": "evergreen",
        "evergreen_id": ev["id"],
        "title": ev.get("title") or "Owl Creek Radio — a word from town",
        "script_excerpt": _script_excerpt(ev.get("script")),
    }


def pick_and_bump(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Pick the least-recently-played ready evergreen, bump its stats, return its
    fallback payload — or None when the pool is empty (caller falls back to bed).

    Bumping ``last_played_at`` + ``play_count`` here (not in the player) keeps the
    rotation correct: each gap-bridge advances the round-robin so repeated polls
    cycle through the pool rather than replaying the same announcement. It does
    NOT touch ``schedule_slots`` or ``seq`` — an evergreen never airs a real slot.
    """
    ev = _least_recently_played(conn)
    if not ev:
        return None
    # Guard against a stale on-disk asset: if the file vanished, skip it (mark it
    # failed so it leaves the rotation) and try the next one.
    rel = ev.get("audio_path")
    if not rel or not (settings.media_dir / rel).exists():
        conn.execute(
            "UPDATE evergreens SET status='failed' WHERE id=?", (ev["id"],)
        )
        return pick_and_bump(conn)
    conn.execute(
        "UPDATE evergreens SET play_count=play_count+1, "
        "last_played_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
        (ev["id"],),
    )
    # Reflect the bump in the returned payload's duration/title from the fresh row.
    return _evergreen_payload(ev)


def get_by_payload_id(
    conn: sqlite3.Connection, payload_id: int
) -> Optional[dict[str, Any]]:
    """Resolve a negative evergreen payload id back to its row (for now-playing)."""
    if payload_id >= EVERGREEN_ID_OFFSET:  # not in the evergreen id space
        return None
    evergreen_id = EVERGREEN_ID_OFFSET - payload_id
    return get_evergreen(conn, evergreen_id)


# ---------------------------------------------------------------------------
# Write helpers (used by scripts/make_evergreens.py + tests)
# ---------------------------------------------------------------------------


def upsert_ready(
    conn: sqlite3.Connection,
    *,
    topic: str,
    title: Optional[str],
    script: str,
    voice_id: Optional[str],
    audio_path: Optional[str],
    duration_sec: Optional[int],
    status: str = "ready",
) -> int:
    """Insert a new evergreen for ``topic`` (or refresh the existing one).

    Idempotent by ``topic``: re-running the generator updates the row in place
    instead of duplicating it, preserving its id (so the on-disk ``<id>.mp3`` and
    the row stay aligned) but resetting rotation stats on a fresh render. Returns
    the evergreen id.
    """
    existing = conn.execute(
        "SELECT id FROM evergreens WHERE topic=? ORDER BY id LIMIT 1", (topic,)
    ).fetchone()
    if existing:
        eid = int(existing["id"])
        conn.execute(
            "UPDATE evergreens SET title=?, script=?, voice_id=?, audio_path=?, "
            "duration_sec=?, status=?, play_count=0, last_played_at=NULL WHERE id=?",
            (title, script, voice_id, audio_path, duration_sec, status, eid),
        )
        return eid
    cur = conn.execute(
        "INSERT INTO evergreens (topic, title, script, voice_id, audio_path, "
        "duration_sec, status) VALUES (?,?,?,?,?,?,?)",
        (topic, title, script, voice_id, audio_path, duration_sec, status),
    )
    return int(cur.lastrowid)


def reserve(
    conn: sqlite3.Connection,
    *,
    topic: str,
    title: Optional[str] = None,
    voice_id: Optional[str] = None,
) -> int:
    """Create (or claim) a ``generating`` evergreen row for ``topic`` and return
    its id — so the generator knows ``<id>.mp3`` before it renders audio.

    Idempotent by topic; an existing row is moved back to ``generating``.
    """
    existing = conn.execute(
        "SELECT id FROM evergreens WHERE topic=? ORDER BY id LIMIT 1", (topic,)
    ).fetchone()
    if existing:
        eid = int(existing["id"])
        conn.execute(
            "UPDATE evergreens SET title=COALESCE(?, title), "
            "voice_id=COALESCE(?, voice_id), status='generating' WHERE id=?",
            (title, voice_id, eid),
        )
        return eid
    cur = conn.execute(
        "INSERT INTO evergreens (topic, title, voice_id, status) "
        "VALUES (?,?,?,'generating')",
        (topic, title, voice_id),
    )
    return int(cur.lastrowid)


def finalize(
    conn: sqlite3.Connection,
    evergreen_id: int,
    *,
    title: Optional[str],
    script: str,
    voice_id: Optional[str],
    audio_path: str,
    duration_sec: Optional[int],
) -> None:
    """Mark a reserved evergreen ``ready`` with its rendered audio + script."""
    conn.execute(
        "UPDATE evergreens SET title=?, script=?, voice_id=?, audio_path=?, "
        "duration_sec=?, status='ready' WHERE id=?",
        (title, script, voice_id, audio_path, duration_sec, evergreen_id),
    )


def mark_failed(
    conn: sqlite3.Connection, evergreen_id: int, error: Optional[str] = None
) -> None:
    conn.execute(
        "UPDATE evergreens SET status='failed' WHERE id=?", (evergreen_id,)
    )
