"""Segment renderer — orchestrates one slot from `planned` to `ready`.

Pipeline (docs/04):
  1. assemble messages (station_context + show.prompt + tips + memory)
  2. LLM → script JSON
  3. ElevenLabs TTS per speech utterance → per-utterance WAVs
  4. concat → voiceover.wav
  5. mix: talk-only → voice-only loudnorm; bed present → sidechain duck + concat
  6. write data/media/slots/<id>.mp3, measure duration via ffprobe
  7. set slot status=ready + audio_path + duration_sec + script + composition_log
On error: status=failed + error.

PHASE-1 GUARANTEE: a talk/news/weather/commercial/station_id segment renders
with TTS only — it never calls the paid Music API. A music bed is mixed in ONLY
when a ready library bed already exists for the slot's mood.

PHASE-2 DRY RUN: when ``settings.RENDER_DRY_RUN`` is true the whole LLM/TTS/Music
chain is skipped and a quiet placeholder of the slot's target duration is
synthesized with ffmpeg instead (see ``_render_dry_run_sync``). This exercises
the SAME ``planned/failed -> rendering -> ready`` transitions and file output so
the playout/buffer loop can be tested live at zero cost. Real-mode behavior is
unchanged.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from ..config import settings
from ..enums import SPOKEN_TYPES
from . import elevenlabs_tts, ffmpeg_mix, llm, memory, music_matcher


class RenderError(RuntimeError):
    pass


def _load_json(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return None


def _get_slot(conn: sqlite3.Connection, slot_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    if not row:
        raise RenderError(f"slot {slot_id} not found")
    return dict(row)


def _get_show(conn: sqlite3.Connection, show_id: Optional[int]) -> Optional[dict[str, Any]]:
    if show_id is None:
        return None
    row = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if not row:
        return None
    show = dict(row)
    show["voices"] = _load_json(show.get("voices")) or []
    show["data_sources"] = _load_json(show.get("data_sources")) or []
    return show


def _get_station_context(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM station_context WHERE id=1").fetchone()
    return dict(row) if row else {}


def _select_tips(
    conn: sqlite3.Connection, show: dict[str, Any], slot_id: int, limit: int = 5
) -> list[dict[str, Any]]:
    """Pull pending tips for a talk/news show that consumes hotline_tips.

    Tips explicitly bound to this slot (by the Director/manual insert) come
    first; the rest are the oldest pending tips. Bind whatever we use to the
    slot via slot_tips so the post-air hook marks them used.
    """
    if "hotline_tips" not in (show.get("data_sources") or []):
        return []

    bound = conn.execute(
        "SELECT t.* FROM tips t JOIN slot_tips st ON st.tip_id=t.id "
        "WHERE st.slot_id=? ORDER BY t.id",
        (slot_id,),
    ).fetchall()
    tips = [dict(r) for r in bound]
    have = {t["id"] for t in tips}

    if len(tips) < limit:
        extra = conn.execute(
            "SELECT * FROM tips WHERE status='pending' ORDER BY id LIMIT ?",
            (limit - len(tips),),
        ).fetchall()
        for r in extra:
            d = dict(r)
            if d["id"] not in have:
                tips.append(d)
                # bind it to this slot for the audit + post-air marking
                conn.execute(
                    "INSERT OR IGNORE INTO slot_tips (slot_id, tip_id) VALUES (?,?)",
                    (slot_id, d["id"]),
                )

    return [
        {
            "id": t["id"],
            "topic": t.get("topic"),
            "text": t["text"],
            "caller_name": t.get("caller_name"),
        }
        for t in tips
    ]


def _speech_items(script: dict[str, Any]) -> list[dict[str, Any]]:
    timeline = script.get("timeline") or []
    return [it for it in timeline if it.get("kind") == "speech" and it.get("text")]


def _voice_for_speaker(show: dict[str, Any], item: dict[str, Any]) -> str:
    """Map a timeline speaker to an ElevenLabs voice id.

    Phase 1 casts a single placeholder voice per show; if voices is a list of
    bare ids we use the first. If voices are dicts with names, match by name.
    """
    voices = show.get("voices") or []
    if not voices:
        return "EXAVITQu4vr4xnSDxMaL"  # placeholder talk host
    if isinstance(voices[0], dict):
        speaker = item.get("speaker")
        for v in voices:
            if v.get("name") == speaker and v.get("voice_id"):
                return v["voice_id"]
        return voices[0].get("voice_id", "EXAVITQu4vr4xnSDxMaL")
    return voices[0]


def render_slot_sync(conn: sqlite3.Connection, slot_id: int) -> dict[str, Any]:
    """Render one slot end-to-end (blocking). Returns the updated slot dict.

    Designed to run in a worker thread; it owns its sqlite connection's writes.
    """
    slot = _get_slot(conn, slot_id)
    show = _get_show(conn, slot.get("show_id"))
    station_ctx = _get_station_context(conn)

    # Lock the slot (planned/failed -> rendering).
    conn.execute(
        "UPDATE schedule_slots SET status='rendering', error=NULL WHERE id=?",
        (slot_id,),
    )

    work_dir = settings.media_dir / "slots" / f"render_{slot_id}"
    work_dir.mkdir(parents=True, exist_ok=True)
    final_mp3 = settings.media_dir / "slots" / f"{slot_id}.mp3"

    # Zero-cost live-loop testing: synthesize a placeholder and skip ALL the
    # LLM/TTS/Music API calls, while exercising the identical status transitions
    # (planned/failed -> rendering -> ready) and file output (slots/<id>.mp3).
    if settings.RENDER_DRY_RUN:
        return _render_dry_run_sync(conn, slot_id, slot, show, final_mp3)

    try:
        if show is None:
            raise RenderError(f"slot {slot_id} has no show; cannot render")

        # --- Stage 1: script ---
        tips = _select_tips(conn, show, slot_id)
        memory_digest = memory.build_digest(conn)
        intent = _load_json(slot.get("intent")) or {}
        script = asyncio.run(
            llm.write_script(
                station_ctx,
                show,
                tips,
                memory_digest,
                model=station_ctx.get("writer_model"),
                intent=intent,
            )
        )
        (work_dir / "script.json").write_text(
            json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # --- Stage 2: TTS per utterance ---
        speeches = _speech_items(script)
        if not speeches:
            raise RenderError("script produced no speech items")
        wavs: list[Path] = []
        for i, item in enumerate(speeches):
            voice_id = _voice_for_speaker(show, item)
            out = work_dir / f"vo_{i:03d}.wav"
            elevenlabs_tts.render_utterance_wav(
                item, voice_id, out, model_id=settings.ELEVENLABS_TTS_MODEL
            )
            wavs.append(out)

        # --- Stage 2b: concat voiceover ---
        voiceover = work_dir / "voiceover.wav"
        ffmpeg_mix.concat_voiceover(wavs, voiceover)

        # --- Stage 3: music bed (LIBRARY ONLY — no paid Music call in phase 1) ---
        bed_path = _maybe_library_bed(conn, show, script, intent)

        # --- Stage 4: mix ---
        composition: dict[str, Any] = {
            "show_id": show["id"],
            "show_type": show.get("type"),
            "utterances": len(speeches),
            "voices_used": sorted({_voice_for_speaker(show, it) for it in speeches}),
            "bed": str(bed_path) if bed_path else None,
            "path": "voice_only" if not bed_path else "bed_mix",
        }
        if bed_path is None:
            # Talk-only path (the phase-1 contract): voice + loudnorm only.
            ffmpeg_mix.mix_voice_only(voiceover, final_mp3)
        else:
            ffmpeg_mix.mix_with_bed(voiceover, bed_path, final_mp3, work_dir=work_dir)

        duration = round(ffmpeg_mix.probe_duration(final_mp3))
        rel_audio = str(final_mp3.relative_to(settings.media_dir))

        conn.execute(
            "UPDATE schedule_slots SET status='ready', audio_path=?, duration_sec=?, "
            "script=?, composition_log=?, error=NULL, "
            "rendered_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (
                rel_audio,
                duration,
                json.dumps(script, ensure_ascii=False),
                json.dumps(composition, ensure_ascii=False),
                slot_id,
            ),
        )
        return _get_slot(conn, slot_id)

    except Exception as exc:  # noqa: BLE001 — record and surface on the slot
        conn.execute(
            "UPDATE schedule_slots SET status='failed', error=?, "
            "render_attempts=render_attempts+1 WHERE id=?",
            (str(exc)[:1000], slot_id),
        )
        raise


def _render_dry_run_sync(
    conn: sqlite3.Connection,
    slot_id: int,
    slot: dict[str, Any],
    show: Optional[dict[str, Any]],
    final_mp3: Path,
) -> dict[str, Any]:
    """RENDER_DRY_RUN path — synthesize a placeholder; no paid API calls.

    Produces a real, playable, loudnorm'd MP3 of the slot's target duration so
    the playout/buffer machinery behaves exactly as in production, but the script
    is a short ``[dry-run] <show name>`` note and composition_log marks the mode.
    The slot is locked to ``rendering`` by the caller before we land here.
    """
    show_name = (show or {}).get("name") or "Owl Creek Radio"
    show_type = (show or {}).get("type")
    target = int((show or {}).get("duration_sec") or 30)
    # Keep dry-run segments short so a live loop turns over quickly, but honor
    # the slot's target so buffer-seconds math stays meaningful.
    target = max(3, min(target, 30))

    script = {
        "segment_title": f"[dry-run] {show_name}",
        "music": None,
        "mode": "dry_run",
        "timeline": [{"kind": "music_solo", "seconds": target}],
    }

    try:
        ffmpeg_mix.synthesize_placeholder(final_mp3, target)
        duration = round(ffmpeg_mix.probe_duration(final_mp3)) or target
        rel_audio = str(final_mp3.relative_to(settings.media_dir))
        composition = {
            "mode": "dry_run",
            "show_id": (show or {}).get("id"),
            "show_type": show_type,
            "target_seconds": target,
            "path": "dry_run_placeholder",
            "bed": None,
        }
        conn.execute(
            "UPDATE schedule_slots SET status='ready', audio_path=?, duration_sec=?, "
            "script=?, composition_log=?, error=NULL, "
            "rendered_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (
                rel_audio,
                duration,
                json.dumps(script, ensure_ascii=False),
                json.dumps(composition, ensure_ascii=False),
                slot_id,
            ),
        )
        return _get_slot(conn, slot_id)
    except Exception as exc:  # noqa: BLE001 — record and surface on the slot
        conn.execute(
            "UPDATE schedule_slots SET status='failed', error=?, "
            "render_attempts=render_attempts+1 WHERE id=?",
            (str(exc)[:1000], slot_id),
        )
        raise


def _track_path(conn: sqlite3.Connection, track_id: Optional[int]) -> Optional[Path]:
    """Resolve a ready music_track id to an on-disk file, or None."""
    if not track_id:
        return None
    row = conn.execute(
        "SELECT path, status FROM music_tracks WHERE id=?", (track_id,)
    ).fetchone()
    if not row or row["status"] != "ready" or not row["path"]:
        return None
    p = settings.media_dir / row["path"]
    return p if p.exists() else None


def _maybe_library_bed(
    conn: sqlite3.Connection,
    show: dict[str, Any],
    script: dict[str, Any],
    intent: Optional[dict[str, Any]] = None,
) -> Optional[Path]:
    """Return the music file for this slot's bed, or None.

    Precedence:
      1. an explicitly assigned ``intent.track_id`` (a Director-injected song
         request that library-matched — honor the listener's dedication);
      2. else the show/script mood bed (talk-type shows stay voice-only unless
         the script explicitly asks for a bed and a matching ready library track
         exists on disk).

    We never trigger an EL Music generation here (phase 1 contract).
    """
    # 1. honor an injected, already-matched track (the dedication).
    assigned = _track_path(conn, (intent or {}).get("track_id"))
    if assigned is not None:
        return assigned

    music_plan = script.get("music") if isinstance(script, dict) else None
    wants_bed = isinstance(music_plan, dict) and music_plan.get("bed")
    show_type = show.get("type")

    if show_type in SPOKEN_TYPES and not wants_bed:
        return None

    script_mood = None
    if isinstance(music_plan, dict) and isinstance(music_plan.get("bed"), dict):
        script_mood = music_plan["bed"].get("mood")

    # Prefer the script's requested bed mood, but fall back to the show's own
    # music_mood — library show-beds are tagged to match it — so a spoken segment
    # reliably gets its atmosphere even when the LLM's mood wording drifts.
    track = None
    for m in (script_mood, show.get("music_mood")):
        if not m:
            continue
        track = music_matcher.match_track(conn, role="bed", mood=m)
        if track and track.get("path"):
            break
    if not track or not track.get("path"):
        return None
    bed_file = settings.media_dir / track["path"]
    return bed_file if bed_file.exists() else None
