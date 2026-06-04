"""Music library — list, one, register, generate (async EL Music), status, delete.

Generation is content-addressed: before paying, we check ``prompt_hash``; a hit
reuses the cached file. The generation itself runs as a FastAPI BackgroundTask
(``generating → ready``). This is phase-4 functionality but fully wired.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status

from ..config import settings
from ..db import connect, get_db
from ..models import (
    MusicGenerateRequest,
    MusicRegister,
    MusicStatusResponse,
    MusicTrack,
)
from ..services import elevenlabs_music, ffmpeg_mix, music_matcher

router = APIRouter()


def _row(row: sqlite3.Row) -> MusicTrack:
    d = dict(row)
    d["is_instrumental"] = bool(d.get("is_instrumental"))
    cl = d.get("composition_log")
    if isinstance(cl, str):
        try:
            d["composition_log"] = json.loads(cl)
        except json.JSONDecodeError:
            pass
    return MusicTrack(**d)


@router.get("/music", response_model=list[MusicTrack])
def list_music(
    source: Optional[str] = Query(None),
    mood: Optional[str] = Query(None),
    genre: Optional[str] = Query(None),
    tempo: Optional[str] = Query(None),
    role: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    conn: sqlite3.Connection = Depends(get_db),
) -> list[MusicTrack]:
    where: list[str] = []
    params: list = []
    for col, val in (("source", source), ("role", role), ("tempo", tempo)):
        if val:
            where.append(f"{col}=?")
            params.append(val)
    for col, val in (("mood", mood), ("genre", genre)):
        if val:
            where.append(f"{col} LIKE ?")
            params.append(f"%{val}%")
    if q:
        where.append("(title LIKE ? OR prompt LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    sql = "SELECT * FROM music_tracks"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC"
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row(r) for r in rows]


@router.get("/music/{track_id}", response_model=MusicTrack)
def get_music(track_id: int, conn: sqlite3.Connection = Depends(get_db)) -> MusicTrack:
    row = conn.execute("SELECT * FROM music_tracks WHERE id=?", (track_id,)).fetchone()
    if not row:
        raise HTTPException(404, "track not found")
    return _row(row)


@router.post("/music", response_model=MusicTrack, status_code=status.HTTP_201_CREATED)
def register_music(
    body: MusicRegister, conn: sqlite3.Connection = Depends(get_db)
) -> MusicTrack:
    """Register an existing file (Suno-batch import)."""
    duration = body.duration_sec
    abspath = settings.media_dir / body.path
    if duration is None and abspath.exists():
        duration = round(ffmpeg_mix.probe_duration(abspath))
    cur = conn.execute(
        "INSERT INTO music_tracks (source, role, title, mood, genre, tempo, bpm, "
        "is_instrumental, duration_sec, path, prompt, status, output_format) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?, 'ready', ?)",
        (
            body.source.value,
            body.role.value,
            body.title,
            body.mood,
            body.genre,
            body.tempo,
            body.bpm,
            1 if body.is_instrumental else 0,
            duration,
            body.path,
            body.prompt,
            body.output_format,
        ),
    )
    row = conn.execute(
        "SELECT * FROM music_tracks WHERE id=?", (cur.lastrowid,)
    ).fetchone()
    return _row(row)


def _run_generation(
    track_id: int, prompt: str, music_length_ms: int, force_instrumental: bool
) -> None:
    """Background task: call EL Music, write file, flip row generating→ready/failed."""
    conn = connect()
    try:
        fmt = settings.ELEVENLABS_MUSIC_OUTPUT_FORMAT
        phash = elevenlabs_music.prompt_hash(prompt, music_length_ms, fmt)

        cached = music_matcher.find_by_prompt_hash(conn, phash)
        if cached and cached.get("path"):
            conn.execute(
                "UPDATE music_tracks SET status='ready', path=?, duration_sec=?, "
                "prompt_hash=?, output_format=? WHERE id=?",
                (
                    cached["path"],
                    cached.get("duration_sec"),
                    phash,
                    fmt,
                    track_id,
                ),
            )
            return

        out_rel = Path("music") / f"{track_id}.mp3"
        out_abs = settings.media_dir / out_rel
        meta = elevenlabs_music.compose(
            prompt=prompt,
            music_length_ms=music_length_ms,
            out_path=out_abs,
            output_format=fmt,
            force_instrumental=force_instrumental,
        )
        duration = round(ffmpeg_mix.probe_duration(out_abs))
        conn.execute(
            "UPDATE music_tracks SET status='ready', path=?, duration_sec=?, "
            "prompt_hash=?, output_format=?, composition_log=? WHERE id=?",
            (
                str(out_rel),
                duration,
                meta["prompt_hash"],
                meta["output_format"],
                json.dumps(meta.get("composition_plan"), ensure_ascii=False)
                if meta.get("composition_plan") is not None
                else None,
                track_id,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        conn.execute(
            "UPDATE music_tracks SET status='failed' WHERE id=?", (track_id,)
        )
        # store the error in composition_log for debugging
        conn.execute(
            "UPDATE music_tracks SET composition_log=? WHERE id=?",
            (json.dumps({"error": str(exc)[:500]}), track_id),
        )
    finally:
        conn.close()


@router.post(
    "/music/generate", response_model=MusicTrack, status_code=status.HTTP_202_ACCEPTED
)
def generate_music(
    body: MusicGenerateRequest,
    background: BackgroundTasks,
    conn: sqlite3.Connection = Depends(get_db),
) -> MusicTrack:
    fmt = body.output_format or settings.ELEVENLABS_MUSIC_OUTPUT_FORMAT
    phash = elevenlabs_music.prompt_hash(body.prompt, body.music_length_ms, fmt)

    cached = music_matcher.find_by_prompt_hash(conn, phash)
    if cached:
        return _row(
            conn.execute(
                "SELECT * FROM music_tracks WHERE id=?", (cached["id"],)
            ).fetchone()
        )

    cur = conn.execute(
        "INSERT INTO music_tracks (source, role, prompt, prompt_hash, status, "
        "output_format, is_instrumental) VALUES ('elevenlabs', ?, ?, ?, 'generating', ?, ?)",
        (
            body.role.value,
            body.prompt,
            phash,
            fmt,
            1 if body.force_instrumental else 0,
        ),
    )
    track_id = int(cur.lastrowid)
    background.add_task(
        _run_generation,
        track_id,
        body.prompt,
        body.music_length_ms,
        body.force_instrumental,
    )
    row = conn.execute("SELECT * FROM music_tracks WHERE id=?", (track_id,)).fetchone()
    return _row(row)


@router.get("/music/{track_id}/status", response_model=MusicStatusResponse)
def music_status(
    track_id: int, conn: sqlite3.Connection = Depends(get_db)
) -> MusicStatusResponse:
    row = conn.execute(
        "SELECT id, status, path, duration_sec FROM music_tracks WHERE id=?",
        (track_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404, "track not found")
    return MusicStatusResponse(**dict(row))


@router.delete("/music/{track_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_music(track_id: int, conn: sqlite3.Connection = Depends(get_db)):
    row = conn.execute("SELECT id FROM music_tracks WHERE id=?", (track_id,)).fetchone()
    if not row:
        raise HTTPException(404, "track not found")
    conn.execute("DELETE FROM music_tracks WHERE id=?", (track_id,))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
