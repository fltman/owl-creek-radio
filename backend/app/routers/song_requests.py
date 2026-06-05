"""Song requests — CRUD + POST /{id}/fulfill (library match → else generate)."""

from __future__ import annotations

import sqlite3
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status

from ..config import settings
from ..db import get_db
from ..models import (
    FulfillResponse,
    SongRequest,
    SongRequestCreate,
    SongRequestUpdate,
)
from ..services import director, music_matcher
from .music import _run_generation  # reuse the async generation worker

router = APIRouter()

# KOWL's sonic fingerprint (docs/01 §Music palette, docs/06). Appended to a
# caller's casual song description before on-demand generation so a freshly
# composed dedication matches the tape-saturated, reverb-drenched library instead
# of arriving conspicuously clean at the most personal moment. Caching is by
# prompt_hash, so the suffixed prompt is still paid once and reused.
_KOWL_MUSIC_STYLE = (
    "Instrumental, slow, nocturnal. Tape-saturated and reverb-drenched, woody and "
    "warm, lo-fi vintage with a faint tape hiss; dreamy and eerie, warm-but-"
    "uncanny — cozy with a low hum of dread underneath — in the after-dark style "
    "of Owl Creek Radio (dream pop / noir torch jazz / reverb-drenched lounge)."
)


def _kowl_music_prompt(description: Optional[str]) -> str:
    """A caller's description, grounded in KOWL's signature sound."""
    base = (description or "an eerie, dreamy late-night instrumental").strip()
    return f"{base} — {_KOWL_MUSIC_STYLE}"


def _row(row: sqlite3.Row) -> SongRequest:
    d = dict(row)
    d["is_explicit"] = bool(d.get("is_explicit"))
    return SongRequest(**d)


@router.get("/song-requests", response_model=list[SongRequest])
def list_requests(
    status_filter: Optional[str] = Query(None, alias="status"),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[SongRequest]:
    if status_filter:
        rows = conn.execute(
            "SELECT * FROM song_requests WHERE status=? ORDER BY id DESC",
            (status_filter,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM song_requests ORDER BY id DESC").fetchall()
    return [_row(r) for r in rows]


@router.post(
    "/song-requests", response_model=SongRequest, status_code=status.HTTP_201_CREATED
)
def create_request(
    body: SongRequestCreate, conn: sqlite3.Connection = Depends(get_db)
) -> SongRequest:
    cur = conn.execute(
        "INSERT INTO song_requests (description, title, artist, dedication, "
        "caller_name, is_explicit, conversation_id) VALUES (?,?,?,?,?,?,?)",
        (
            body.description,
            body.title,
            body.artist,
            body.dedication,
            body.caller_name,
            1 if body.is_explicit else 0,
            body.conversation_id,
        ),
    )
    # docs/03 §4 — library-match + assign/reserve a PLANNED music slot now.
    director.inject_song_request(conn, int(cur.lastrowid))
    row = conn.execute(
        "SELECT * FROM song_requests WHERE id=?", (cur.lastrowid,)
    ).fetchone()
    return _row(row)


@router.get("/song-requests/{req_id}", response_model=SongRequest)
def get_request(req_id: int, conn: sqlite3.Connection = Depends(get_db)) -> SongRequest:
    row = conn.execute("SELECT * FROM song_requests WHERE id=?", (req_id,)).fetchone()
    if not row:
        raise HTTPException(404, "song request not found")
    return _row(row)


@router.put("/song-requests/{req_id}", response_model=SongRequest)
def update_request(
    req_id: int, body: SongRequestUpdate, conn: sqlite3.Connection = Depends(get_db)
) -> SongRequest:
    row = conn.execute("SELECT id FROM song_requests WHERE id=?", (req_id,)).fetchone()
    if not row:
        raise HTTPException(404, "song request not found")
    fields = body.model_dump(exclude_unset=True)
    if "is_explicit" in fields and fields["is_explicit"] is not None:
        fields["is_explicit"] = 1 if fields["is_explicit"] else 0
    if fields:
        cols = ", ".join(f"{k}=?" for k in fields)
        conn.execute(
            f"UPDATE song_requests SET {cols} WHERE id=?",
            list(fields.values()) + [req_id],
        )
    row = conn.execute("SELECT * FROM song_requests WHERE id=?", (req_id,)).fetchone()
    return _row(row)


@router.delete("/song-requests/{req_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_request(req_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT id FROM song_requests WHERE id=?", (req_id,)).fetchone()
    if not row:
        raise HTTPException(404, "song request not found")
    conn.execute("DELETE FROM song_requests WHERE id=?", (req_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/song-requests/{req_id}/fulfill", response_model=FulfillResponse)
def fulfill(
    req_id: int,
    background: BackgroundTasks,
    conn: sqlite3.Connection = Depends(get_db),
) -> FulfillResponse:
    """Match a library track by mood/genre/tempo; else queue EL Music generation."""
    row = conn.execute("SELECT * FROM song_requests WHERE id=?", (req_id,)).fetchone()
    if not row:
        raise HTTPException(404, "song request not found")
    request = dict(row)

    track = music_matcher.match_for_request(conn, request)
    if track:
        conn.execute(
            "UPDATE song_requests SET status='matched', music_track_id=? WHERE id=?",
            (track["id"], req_id),
        )
        # docs/03 §4 — also land the matched track (+ dedication) in the nearest
        # PLANNED music slot that allows song_requests, so it actually airs.
        director.assign_matched_request_to_slot(conn, req_id, track["id"], request)
        return FulfillResponse(
            resolution="matched", music_track_id=track["id"], song_request_id=req_id
        )

    # No library match. The paid on-demand path (ElevenLabs Music v2) is GUARDED:
    # it must never fire in a dry-run/test context, and the operator can switch it
    # off entirely. When disabled we DON'T spend money or strand the request in a
    # 'generating' state — we leave it pending for a later planning/import pass.
    if settings.RENDER_DRY_RUN or not settings.MUSIC_GEN_ENABLED:
        conn.execute(
            "UPDATE song_requests SET status='pending' WHERE id=?", (req_id,)
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "no library match and on-demand music generation is disabled "
            "(RENDER_DRY_RUN/MUSIC_GEN_ENABLED) — request left pending",
        )

    # Generate on demand (queued; never blocks playout). The background worker
    # composes via ElevenLabs Music v2, caches by prompt_hash, and flips the row
    # to 'ready'; the reserved slot picks it up when the renderer runs.
    prompt = _kowl_music_prompt(request.get("description"))
    cur = conn.execute(
        "INSERT INTO music_tracks (source, role, prompt, status, output_format) "
        "VALUES ('elevenlabs','track',?, 'generating', ?)",
        (prompt, settings.ELEVENLABS_MUSIC_OUTPUT_FORMAT),
    )
    track_id = int(cur.lastrowid)
    conn.execute(
        "UPDATE song_requests SET status='generated', music_track_id=? WHERE id=?",
        (track_id, req_id),
    )
    # Reserve a music slot a few ahead for the (still-generating) track.
    director.reserve_slot_for_pending_request(conn, req_id, track_id, request)
    background.add_task(_run_generation, track_id, prompt, 30000, True)
    return FulfillResponse(
        resolution="generating", music_track_id=track_id, song_request_id=req_id
    )
