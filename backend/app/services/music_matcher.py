"""Library-first music matching (docs/04 §Stage 3, docs/03 §4).

A song request resolves against the pre-built library by mood/genre/tempo with
a random tie-break (so the same bed isn't reused every hour). On no match the
caller falls back to on-demand ElevenLabs Music generation.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Optional


def match_track(
    conn: sqlite3.Connection,
    *,
    role: str = "track",
    mood: Optional[str] = None,
    genre: Optional[str] = None,
    tempo: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Return a ready library track matching the given facets, or None."""
    where = ["status='ready'", "path IS NOT NULL"]
    params: list[Any] = []
    if role:
        where.append("role=?")
        params.append(role)
    if mood:
        where.append("mood LIKE ?")
        params.append(f"%{mood}%")
    if genre:
        where.append("genre LIKE ?")
        params.append(f"%{genre}%")
    if tempo:
        where.append("tempo=?")
        params.append(tempo)

    sql = (
        "SELECT * FROM music_tracks WHERE "
        + " AND ".join(where)
        + " ORDER BY RANDOM() LIMIT 1"
    )
    row = conn.execute(sql, tuple(params)).fetchone()
    return dict(row) if row else None


def find_by_prompt_hash(conn: sqlite3.Connection, prompt_hash: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT * FROM music_tracks WHERE prompt_hash=? AND status='ready' LIMIT 1",
        (prompt_hash,),
    ).fetchone()
    return dict(row) if row else None


def match_for_request(
    conn: sqlite3.Connection, request: dict[str, Any]
) -> Optional[dict[str, Any]]:
    """Best-effort library match for a song request by its description text.

    Cheap heuristic: scan the description for known mood/genre tokens; fall back
    to any ready ``track`` if nothing specific matches.
    """
    desc = (request.get("description") or "").lower()
    moods = [
        "dreamy", "eerie", "intimate", "melancholy", "nocturnal",
        "hypnotic", "wistful", "warm", "tender",
    ]
    mood = next((m for m in moods if m in desc), None)
    track = match_track(conn, role="track", mood=mood)
    if track:
        return track
    return match_track(conn, role="track")
