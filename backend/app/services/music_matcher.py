"""Library-first music matching (docs/04 §Stage 3, docs/03 §4).

A song request resolves against the pre-built library by scoring the request
text against each track's title/genre/mood (deterministic, no LLM); routine
music-block rotation picks the least-recently-played track so the same song
isn't aired back-to-back. On no match the caller may fall back to on-demand
ElevenLabs Music generation (guarded — see ``routers.song_requests``).
"""

from __future__ import annotations

import random
import re
import sqlite3
from typing import Any, Iterable, Optional


def match_track(
    conn: sqlite3.Connection,
    *,
    role: str = "track",
    mood: Optional[str] = None,
    genre: Optional[str] = None,
    tempo: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Return a ready library track matching the given facets, or None.

    Random tie-break (so e.g. the same bed isn't reused every hour). For
    rotation-aware *track* selection prefer :func:`pick_track`.
    """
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


# ---------------------------------------------------------------------------
# Rotation (phase 4) — least-recently-played track selection + play bookkeeping
# ---------------------------------------------------------------------------


def pick_track(
    conn: sqlite3.Connection,
    *,
    mood: Optional[str] = None,
    genre: Optional[str] = None,
    avoid_ids: Optional[Iterable[int]] = None,
    prefer_tempo: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Pick a ready ``role='track'`` library song, least-recently-played first.

    Ordering: tracks never played (``last_played_at IS NULL``) come first, then
    by oldest ``last_played_at`` — so the catalog rotates and the same song isn't
    aired back-to-back. Ties (e.g. several never-played tracks) are broken
    RANDOMLY in Python so a cold library doesn't always pick the lowest id.

    ``avoid_ids`` (e.g. the immediately-previous track) are skipped unless they
    are the only candidates left. An optional ``mood``/``genre`` filter narrows
    the pool first; if a filtered pool is empty we widen to the whole track set
    so a music slot never starves.
    """
    avoid = {int(x) for x in (avoid_ids or [])}

    def _query(use_filters: bool) -> list[dict[str, Any]]:
        where = ["status='ready'", "path IS NOT NULL", "role='track'"]
        params: list[Any] = []
        if use_filters and mood:
            where.append("mood LIKE ?")
            params.append(f"%{mood}%")
        if use_filters and genre:
            where.append("genre LIKE ?")
            params.append(f"%{genre}%")
        sql = (
            "SELECT * FROM music_tracks WHERE "
            + " AND ".join(where)
            # NULLs first (never played), then oldest first; RANDOM breaks ties.
            + " ORDER BY (last_played_at IS NOT NULL), last_played_at, RANDOM()"
        )
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]

    rows = _query(use_filters=True)
    # Widen to the whole catalog when the palette filter (a) returns nothing OR
    # (b) returns only avoid'd tracks — so the palette is a *preference*, never a
    # cage that forces the same song to repeat back-to-back. We only fall back to
    # airing an avoid'd track when the ENTIRE catalog is avoid'd.
    if (mood or genre) and (
        not rows or all(int(r["id"]) in avoid for r in rows)
    ):
        widened = _query(use_filters=False)
        if widened:
            rows = widened
    if not rows:
        return None

    # Prefer candidates not in avoid; fall back to the full list if that empties.
    preferred = [r for r in rows if int(r["id"]) not in avoid]
    pool = preferred or rows

    # Arc-of-the-night tempo lean: prefer tracks of the requested tempo when any
    # are free, but never starve — fall back to the full pool if none match. A
    # soft preference layered ON TOP of the least-recently-played rotation.
    if prefer_tempo:
        want = prefer_tempo.strip().lower()
        tempo_pool = [r for r in pool if str(r.get("tempo") or "").strip().lower() == want]
        if tempo_pool:
            pool = tempo_pool

    # All NULL-last_played rows tie at the front; pick randomly among that head
    # group so a never-played catalog rotates instead of always taking id-order.
    head_key = (pool[0]["last_played_at"] is not None, pool[0]["last_played_at"])
    head = [
        r for r in pool
        if (r["last_played_at"] is not None, r["last_played_at"]) == head_key
    ]
    return random.choice(head)


def bump_play_stats(conn: sqlite3.Connection, track_id: int) -> None:
    """Mark a track as just-aired: ++play_count and set last_played_at=now.

    Drives the least-recently-played rotation in :func:`pick_track`. Idempotency
    isn't required — each air is a real play — so this is an unconditional bump.
    """
    conn.execute(
        "UPDATE music_tracks SET play_count=COALESCE(play_count,0)+1, "
        "last_played_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
        (track_id,),
    )


# ---------------------------------------------------------------------------
# Request → track matching (deterministic scoring)
# ---------------------------------------------------------------------------

# Mood/genre vocabulary present in the seeded library (docs/06). Mapped to the
# request words a caller is likely to use, so "something dreamy / a slow dance /
# spooky surf" lands on a tonally-right track without an LLM.
_MOOD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "dreamy": ("dream", "dreamy", "hazy", "floaty"),
    "eerie": ("eerie", "spooky", "creepy", "haunting", "haunted", "unsettling", "strange"),
    "intimate": ("intimate", "close", "whisper", "tender", "soft", "quiet"),
    "melancholy": ("melancholy", "sad", "blue", "heartbreak", "heartbroken", "lonely", "longing", "mournful"),
    "nocturnal": ("nocturnal", "night", "midnight", "late", "3am", "dark"),
    "hypnotic": ("hypnotic", "trance", "droning", "drone", "minimal", "hazy"),
    "wistful": ("wistful", "nostalgic", "bittersweet", "yearning", "waltz"),
    "warm": ("warm", "cozy", "comfort", "comforting"),
    "tender": ("tender", "sweet", "gentle", "loving", "love"),
    "slow-burning dread": ("dread", "ominous", "menacing", "doom", "lullaby"),
}

# Genre words → the library's genre tokens, so a caller naming a style scores it.
_GENRE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "dream pop": ("dream pop", "dreampop", "dream-pop", "beach house", "mazzy"),
    "noir torch jazz": ("torch", "noir", "jazz", "lounge", "croon", "sultry"),
    "slow surf": ("surf", "tremolo", "twangy", "isaak"),
    "doo-wop ballad": ("doo-wop", "doowop", "doo wop", "harmony", "prom", "orbison"),
    "dark ambient americana": ("americana", "ambient", "lap steel", "lap-steel"),
    "country waltz": ("country", "waltz", "pedal steel", "3/4"),
    "1950s pop": ("1950s", "fifties", "crooner", "vintage pop"),
    "reverb torch": ("reverb", "torch", "smoky"),
    "minimalist piano cello": ("piano", "cello", "minimalist", "classical", "instrumental"),
    "doom-jazz lounge": ("doom", "saxophone", "sax", "doom-jazz", "lounge"),
    "slowcore ballad": ("slowcore", "slow", "ballad"),
}

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: Optional[str]) -> set[str]:
    return set(_TOKEN_RE.findall((text or "").lower()))


def _score_track(desc: str, desc_tokens: set[str], track: dict[str, Any]) -> int:
    """Deterministic overlap score of a request description against one track.

    Points (higher = better tonal fit):
      * +6 a title word the caller used (a near-explicit ask for that song),
      * +4 the track's mood (via synonyms) appears in the request,
      * +3 the track's genre (via synonyms) appears in the request,
      * +2 a bare token overlap between request and title/genre/mood.
    Pure-substring/synonym based → fully reproducible and unit-testable.
    """
    score = 0
    title = (track.get("title") or "").lower()
    mood = (track.get("mood") or "").lower()
    genre = (track.get("genre") or "").lower()

    title_tokens = _tokens(title) - {"the", "a", "an", "at", "in", "on", "of"}
    if title_tokens & desc_tokens:
        score += 6

    for canon, syns in _MOOD_SYNONYMS.items():
        if canon in mood or any(canon == m for m in (mood,)):
            if any(s in desc for s in syns):
                score += 4
                break
    # also reward when the track's literal mood word(s) appear in the request
    for w in _tokens(mood):
        if len(w) > 3 and w in desc_tokens:
            score += 2
            break

    for canon, syns in _GENRE_SYNONYMS.items():
        if canon in genre or canon == genre:
            if any(s in desc for s in syns):
                score += 3
                break
    for w in _tokens(genre):
        if len(w) > 3 and w in desc_tokens:
            score += 2
            break

    return score


def match_for_request(
    conn: sqlite3.Connection, request: dict[str, Any]
) -> Optional[dict[str, Any]]:
    """Best library track for a song request by its description (deterministic).

    Scores every ready ``role='track'`` song against the request's
    title/description text (title hit, mood synonym, genre synonym, token
    overlap) and returns the highest scorer; ties broken by least-recently-played
    then lowest id (stable + testable). When NOTHING scores above zero, falls back
    to the least-recently-played track so a request still airs *something*
    kindred. Returns None only when the library has no track at all.
    """
    desc_text = " ".join(
        str(request.get(k) or "") for k in ("title", "description", "artist")
    ).lower()
    desc_tokens = _tokens(desc_text)

    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM music_tracks WHERE status='ready' AND path IS NOT NULL "
            "AND role='track'"
        ).fetchall()
    ]
    if not rows:
        return None

    scored = [(t, _score_track(desc_text, desc_tokens, t)) for t in rows]
    best_score = max(s for _t, s in scored)
    if best_score <= 0:
        # nothing tonally specific matched → least-recently-played fallback.
        return pick_track(conn)

    # Tie-break: among top scorers prefer least-recently-played, then lowest id.
    def _sort_key(item: tuple[dict[str, Any], int]):
        t, s = item
        lpa = t.get("last_played_at")
        return (-s, lpa is not None, lpa or "", int(t["id"]))

    scored.sort(key=_sort_key)
    return scored[0][0]
