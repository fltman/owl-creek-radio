"""Playout / playhead logic — the browser drains the queue (docs/02 §player).

Free-running time: ordering is purely by ``schedule_slots.seq``. The browser:
  - on load asks ``now_playing`` (resumes mid-slot from ``playout_state``);
  - on each ``ended`` calls ``advance(finished_slot_id)`` which atomically airs
    the finished slot, fires the post-air memory hook, and returns the lowest-seq
    ``ready`` slot — or the evergreen fallback bed (id:-1) WITHOUT consuming a
    real slot when none is ready (gap protection).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Optional

from ..config import settings
from . import evergreens, memory

FALLBACK_ID = -1


def _media_url(rel_path: Optional[str]) -> Optional[str]:
    if not rel_path:
        return None
    return f"/media/{rel_path.lstrip('/')}"


def get_playout_state(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM playout_state WHERE id=1").fetchone()
    return dict(row) if row else {}


def _set_playhead(
    conn: sqlite3.Connection,
    slot_id: Optional[int],
    seq: Optional[float],
    offset_sec: float = 0.0,
    is_fallback: bool = False,
    playing: bool = True,
) -> None:
    conn.execute(
        "UPDATE playout_state SET current_slot_id=?, current_seq=?, offset_sec=?, "
        "is_fallback=?, playing=?, "
        "started_at=COALESCE(started_at, strftime('%Y-%m-%dT%H:%M:%SZ','now')), "
        "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=1",
        (slot_id, seq, offset_sec, 1 if is_fallback else 0, 1 if playing else 0),
    )


def fallback_payload() -> dict[str, Any]:
    """The ambient-bed gap-fallback descriptor — rung 3, the final fallback.

    Does NOT consume a slot. Carries ``fallback_kind:"bed"`` so the player can
    distinguish it from an evergreen filler (rung 2).
    """
    rel = settings.FALLBACK_BED_PATH
    abspath: Path = settings.fallback_bed_abspath
    return {
        "slot_id": FALLBACK_ID,
        "seq": None,
        "show_id": None,
        "audio_path": rel if abspath.exists() else None,
        "audio_url": _media_url(rel) if abspath.exists() else None,
        "duration_sec": None,
        "is_fallback": True,
        "fallback_kind": "bed",
        "title": "Owl Creek Radio — between the lights",
    }


def now_playing(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Return the current airing slot reflecting persisted playout_state, or None."""
    state = get_playout_state(conn)
    slot_id = state.get("current_slot_id")
    if state.get("is_fallback"):
        payload = fallback_payload()
        payload["offset_sec"] = state.get("offset_sec", 0.0)
        return payload
    if not slot_id:
        return None
    row = conn.execute(
        "SELECT * FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()
    if not row:
        return None
    slot = dict(row)
    return {
        "slot_id": slot["id"],
        "seq": slot["seq"],
        "show_id": slot.get("show_id"),
        "audio_path": slot.get("audio_path"),
        "audio_url": _media_url(slot.get("audio_path")),
        "duration_sec": slot.get("duration_sec"),
        "offset_sec": state.get("offset_sec", 0.0),
        "is_fallback": False,
        "script": slot.get("script"),
    }


def _lowest_ready(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM schedule_slots WHERE status='ready' ORDER BY seq LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def advance(
    conn: sqlite3.Connection, finished_slot_id: Optional[int]
) -> dict[str, Any]:
    """Atomically air the finished slot + post-air hook, return the next item.

    Returns a NextSlot-shaped dict. If no ready slot exists, returns the
    fallback bed without consuming a slot or advancing seq.
    """
    # 1. Air the finished slot (idempotent: only if it isn't already aired).
    if finished_slot_id and finished_slot_id > 0:
        row = conn.execute(
            "SELECT * FROM schedule_slots WHERE id=?", (finished_slot_id,)
        ).fetchone()
        if row and row["status"] != "aired":
            conn.execute(
                "UPDATE schedule_slots SET status='aired', "
                "aired_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                (finished_slot_id,),
            )
            # post-air memory hook (continuity bookkeeping)
            try:
                memory.post_air_hook(conn, dict(row))
            except Exception:  # noqa: BLE001 — never let bookkeeping break playout
                pass

    # 2. Rung 1 — the next ready real slot.
    nxt = _lowest_ready(conn)
    if nxt:
        _set_playhead(conn, nxt["id"], nxt["seq"], offset_sec=0.0, is_fallback=False)
        return {
            "slot_id": nxt["id"],
            "seq": nxt["seq"],
            "show_id": nxt.get("show_id"),
            "audio_path": nxt.get("audio_path"),
            "audio_url": _media_url(nxt.get("audio_path")),
            "duration_sec": nxt.get("duration_sec"),
            "is_fallback": False,
            "fallback_kind": None,
            "title": None,
        }

    # 3. Rung 2 — least-recently-played evergreen filler (preferred over the bed).
    #    Bumps the evergreen's rotation stats but does NOT consume a real slot or
    #    advance seq — the playhead is parked in fallback exactly like the bed.
    ever = evergreens.pick_and_bump(conn)
    if ever:
        _set_playhead(conn, None, None, offset_sec=0.0, is_fallback=True)
        return ever

    # 4. Rung 3 — ambient Fog Roll bed, the final fallback. Do not consume a slot.
    _set_playhead(conn, None, None, offset_sec=0.0, is_fallback=True)
    return fallback_payload()


def record_progress(
    conn: sqlite3.Connection, slot_id: int, offset_sec: float, playing: bool
) -> dict[str, Any]:
    """Persist playhead position; return {ready_ahead_seconds, should_prefetch}.

    Any negative ``slot_id`` is a fallback handle — ``-1`` is the ambient bed,
    the evergreen offset space (≤ ``-1000``) is an evergreen filler. Both park the
    playhead in fallback without touching a real slot/seq.
    """
    is_fallback = slot_id < 0
    seq = None
    if not is_fallback:
        row = conn.execute(
            "SELECT seq FROM schedule_slots WHERE id=?", (slot_id,)
        ).fetchone()
        seq = row["seq"] if row else None
    _set_playhead(
        conn,
        None if is_fallback else slot_id,
        seq,
        offset_sec=offset_sec,
        is_fallback=is_fallback,
        playing=playing,
    )
    ready_ahead = ready_ahead_seconds(conn, seq)
    # prefetch when we're near the end of the current slot OR buffer is thin
    cur_dur = None
    if not is_fallback:
        r = conn.execute(
            "SELECT duration_sec FROM schedule_slots WHERE id=?", (slot_id,)
        ).fetchone()
        cur_dur = r["duration_sec"] if r else None
    near_end = bool(cur_dur) and offset_sec >= max(0.0, cur_dur - 10)
    should_prefetch = near_end or is_fallback or ready_ahead < 60
    return {"ready_ahead_seconds": ready_ahead, "should_prefetch": should_prefetch}


def ready_ahead_seconds(
    conn: sqlite3.Connection, current_seq: Optional[float]
) -> float:
    """Sum of duration of ready slots ahead of the playhead seq.

    When ``current_seq`` is None (nothing airing yet) the whole ready set counts
    as "ahead" — the next ``/player/next`` will hand out the lowest-seq ready
    slot, so all ready audio is genuinely in front of the listener.
    """
    if current_seq is None:
        row = conn.execute(
            "SELECT COALESCE(SUM(duration_sec),0) AS s FROM schedule_slots "
            "WHERE status='ready'"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COALESCE(SUM(duration_sec),0) AS s FROM schedule_slots "
            "WHERE status='ready' AND seq > ?",
            (current_seq,),
        ).fetchone()
    return float(row["s"]) if row else 0.0


def ready_ahead_count(
    conn: sqlite3.Connection, current_seq: Optional[float]
) -> int:
    """Number of READY slots ahead of the playhead (drives the count floor).

    Mirrors ``ready_ahead_seconds`` but counts slots, so the worker/dashboard
    can guarantee at least one ready slot is queued ahead even when a couple of
    long ready slots already satisfy the seconds target.
    """
    if current_seq is None:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM schedule_slots WHERE status='ready'"
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM schedule_slots "
            "WHERE status='ready' AND seq > ?",
            (current_seq,),
        ).fetchone()
    return int(row["c"]) if row else 0


def coming_up(conn: sqlite3.Connection, limit: int = 5) -> list[dict[str, Any]]:
    """The 'coming up next' rail — not-yet-aired slots by seq."""
    state = get_playout_state(conn)
    cur_seq = state.get("current_seq")
    # LEFT JOIN the music track so a dedication / queued song shows its title on
    # the rail (the slot's music_track_id is set on injection and on render).
    base_select = (
        "SELECT s.*, sh.name AS show_name, sh.type AS type, mt.title AS track_title "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "LEFT JOIN music_tracks mt ON mt.id=s.music_track_id "
    )
    if cur_seq is not None:
        rows = conn.execute(
            base_select
            + "WHERE s.status IN ('ready','rendering','planned') AND s.seq > ? "
            "ORDER BY s.seq LIMIT ?",
            (cur_seq, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            base_select
            + "WHERE s.status IN ('ready','rendering','planned') "
            "ORDER BY s.seq LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def history(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    """Recently-aired segments, newest first — the 'earlier tonight' / rewind feed.

    The rendered audio is cached on disk and never purged, so aired slots can be
    replayed. We surface only aired slots that actually have audio (never replay
    silence), enriched with show + track fields (the same LEFT JOINs as the
    coming-up rail) so the rewind card renders verbatim. Ordered by ``seq`` DESC —
    the authoritative monotonic timeline — not the ISO ``aired_at`` (display only).
    """
    rows = conn.execute(
        "SELECT s.*, sh.name AS show_name, sh.type AS show_type, "
        "mt.title AS track_title, mt.mood AS track_mood, mt.genre AS track_genre "
        "FROM schedule_slots s "
        "LEFT JOIN shows sh ON sh.id=s.show_id "
        "LEFT JOIN music_tracks mt ON mt.id=s.music_track_id "
        "WHERE s.status='aired' AND s.audio_path IS NOT NULL "
        "ORDER BY s.seq DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
