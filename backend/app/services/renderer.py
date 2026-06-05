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

PHASE-1 GUARANTEE: a talk/news/weather/commercial segment renders with TTS only
— it never calls the paid Music API. A music bed is mixed in ONLY when a ready
library bed already exists for the slot's mood.

PHASE-4 REAL MUSIC ON AIR: a ``music_block`` slot (The Roadhouse Hour) renders
TRACK-BACKED — a SHORT DJ intro (the show's cast voice) then an ACTUAL library
song, each loudnorm'd to the −16 LUFS station target and concatenated into one
slot mp3. The track is the Director-injected dedication (``intent.track_id``)
when present, else the least-recently-played library ``track`` matching the
show's palette. A ``station_id`` slot PREFERS an imported sung ident
(role=station_id/jingle) when one exists, falling back to the TTS ident. Both
paths use only files already on disk (library audio) + TTS — NO paid Music call.

PHASE-2 DRY RUN: when ``settings.RENDER_DRY_RUN`` is true the whole LLM/TTS/Music
chain is skipped and a placeholder is synthesized with ffmpeg instead (see
``_render_dry_run_sync``). The music_block/station_id paths STILL produce a real
TRACK-BACKED slot (a real library track + a synthesized placeholder intro) so the
music path is verifiable at zero cost. This exercises the SAME
``planned/failed -> rendering -> ready`` transitions and file output so the
playout/buffer loop can be tested live for free. Real-mode behavior is unchanged.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

from ..config import settings
from ..enums import SPOKEN_TYPES
from . import elevenlabs_tts, ffmpeg_mix, llm, memory, music_matcher, night_phase


class RenderError(RuntimeError):
    pass


# The Roadhouse Hour DJ "speaks little, every word placed" — the music_block
# script is only the spoken connective tissue around the song, so we cap the
# intro to a couple of short utterances no matter what the writer returns.
MUSIC_INTRO_UTTERANCE_CAP = 2
# Dry-run placeholder intro length (seconds) for a track-backed segment.
DRY_RUN_INTRO_SECONDS = 4.0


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


def _night_context() -> tuple[Any, dict[str, Any]]:
    """The current night phase + the small ``night`` dict for the writer prompt.

    Computed at render time (≈ air time, within the buffer window) so the host's
    tone and the music tempo age with the real night (arc-of-the-night). The phase
    object also carries the music-tempo lean for the Roadhouse track pick.
    """
    phase = night_phase.current_phase()
    night = {
        "time_phrase": night_phase.approx_time_phrase(),
        "descriptor": phase.descriptor,
        "label": phase.label,
    }
    return phase, night


# eleven_v3 stability per show type — the bible's voice directions made literal.
# Lower = more expressive/breathy/variable (intimate, drifting); higher = steadier
# (a ceremonial ident, a composed anchor). So a whispered talk link and a station
# ident no longer render with identical delivery.
SHOW_TYPE_STABILITY: dict[str, float] = {
    "news": 0.45,         # measured late-shift anchor; low variance so dread leaks
    "weather": 0.30,      # soft, dreamy, close-mic bedtime narrator
    "commercial": 0.42,   # earnest old-AM pitchman, warm
    "talk": 0.30,         # intimate confidant, expressive, lets thoughts trail off
    "music_block": 0.35,  # smoky DJ — speaks little, every word placed
    "station_id": 0.50,   # the tower speaking — ceremonial, resonant, consistent
}
DEFAULT_STABILITY = 0.4


def _voice_stability(show: Optional[dict[str, Any]]) -> float:
    return SHOW_TYPE_STABILITY.get((show or {}).get("type"), DEFAULT_STABILITY)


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

    dry_run = bool(settings.RENDER_DRY_RUN)
    # intent must be a dict (the Director's structured per-slot note). A manual
    # slot may carry a free-text string intent (e.g. the "Render & play now"
    # button) — JSON-encoded by the slots router it round-trips back to a str, so
    # coerce any non-dict to {} rather than calling .get() on a string later.
    parsed_intent = _load_json(slot.get("intent"))
    intent = parsed_intent if isinstance(parsed_intent, dict) else {}

    # Arc-of-the-night: the real hour shapes the host's tone + the track tempo.
    phase, night = _night_context()

    # --- Phase-4 dispatch: track-backed music + sung station idents -----------
    # These paths run in BOTH real and dry-run mode (the music must actually air
    # even when verifying the loop at zero cost): they select a REAL library
    # track and, in dry-run, swap only the LLM/TTS DJ intro for a synthesized
    # placeholder — NO paid API is touched. They run BEFORE the generic dry-run
    # placeholder so a music_block/station_id slot is always TRACK-BACKED.
    if show is not None and show.get("type") == "music_block":
        try:
            return _render_music_block(
                conn, slot_id, slot, show, station_ctx, intent, work_dir,
                final_mp3, dry_run=dry_run, phase=phase, night=night,
            )
        except Exception as exc:  # noqa: BLE001 — record + surface on the slot
            conn.execute(
                "UPDATE schedule_slots SET status='failed', error=?, "
                "render_attempts=render_attempts+1 WHERE id=?",
                (str(exc)[:1000], slot_id),
            )
            raise

    if show is not None and show.get("type") == "station_id":
        try:
            sung = _render_station_id_with_ident(
                conn, slot_id, slot, show, intent, final_mp3, dry_run=dry_run
            )
        except Exception as exc:  # noqa: BLE001
            conn.execute(
                "UPDATE schedule_slots SET status='failed', error=?, "
                "render_attempts=render_attempts+1 WHERE id=?",
                (str(exc)[:1000], slot_id),
            )
            raise
        if sung is not None:
            return sung
        # else: no sung ident available → fall through to the TTS/dry-run ident.

    # Zero-cost live-loop testing for the spoken types: synthesize a placeholder
    # and skip ALL the LLM/TTS/Music API calls, while exercising the identical
    # status transitions (planned/failed -> rendering -> ready) + file output.
    if dry_run:
        return _render_dry_run_sync(conn, slot_id, slot, show, final_mp3)

    try:
        if show is None:
            raise RenderError(f"slot {slot_id} has no show; cannot render")

        # --- Stage 1: script ---
        tips = _select_tips(conn, show, slot_id)
        memory_digest = memory.build_digest(conn)
        script = asyncio.run(
            llm.write_script(
                station_ctx,
                show,
                tips,
                memory_digest,
                model=station_ctx.get("writer_model"),
                intent=intent,
                night=night,
            )
        )
        (work_dir / "script.json").write_text(
            json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # --- Stage 2: TTS per utterance ---
        speeches = _speech_items(script)
        if not speeches:
            raise RenderError("script produced no speech items")
        stability = _voice_stability(show)
        wavs: list[Path] = []
        for i, item in enumerate(speeches):
            voice_id = _voice_for_speaker(show, item)
            out = work_dir / f"vo_{i:03d}.wav"
            elevenlabs_tts.render_utterance_wav(
                item, voice_id, out, model_id=settings.ELEVENLABS_TTS_MODEL,
                stability=stability,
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


def _track_row(conn: sqlite3.Connection, track_id: Optional[int]) -> Optional[dict[str, Any]]:
    """Resolve a ready music_track id to its full row IF the file exists, else None."""
    if not track_id:
        return None
    row = conn.execute("SELECT * FROM music_tracks WHERE id=?", (track_id,)).fetchone()
    if not row or row["status"] != "ready" or not row["path"]:
        return None
    if not (settings.media_dir / row["path"]).exists():
        return None
    return dict(row)


def _recent_aired_track_ids(conn: sqlite3.Connection, limit: int = 1) -> list[int]:
    """The ``music_track_id``s of the most-recently-aired music slots.

    Used to avoid repeating the immediately-previous song. Derived from the
    durable ``schedule_slots`` (aired, music-backed) so it survives restarts.
    """
    rows = conn.execute(
        "SELECT music_track_id FROM schedule_slots "
        "WHERE status='aired' AND music_track_id IS NOT NULL "
        "ORDER BY aired_at DESC, seq DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [int(r["music_track_id"]) for r in rows if r["music_track_id"] is not None]


def _select_music_track(
    conn: sqlite3.Connection,
    show: dict[str, Any],
    intent: dict[str, Any],
    *,
    prefer_tempo: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Pick the song a music_block slot will AIR (phase 4).

    Precedence:
      1. an explicit Director-injected dedication (``intent.track_id``) — honor
         the listener's request and air that exact track (regardless of tempo);
      2. else the least-recently-played library ``role='track'`` song matching the
         show's palette (``music_mood``), avoiding the immediately-previous track
         so the catalog rotates and nothing repeats back-to-back.
    ``prefer_tempo`` (arc-of-the-night) is a soft lean toward 'slow'/'mid' tracks
    so the catalog eases slower in the dead hours — a preference, never a cage
    (it falls back to the full rotation when no track of that tempo is free).
    Returns the full track row (with on-disk path) or None when the library is
    empty.
    """
    assigned = _track_row(conn, intent.get("track_id"))
    if assigned is not None:
        return assigned
    # Avoid the last few aired songs (not just the immediately-previous one) so the
    # catalog doesn't visibly recur within an hour. pick_track degrades gracefully
    # if the whole catalog ends up avoided, so widening is safe on a small library.
    avoid = _recent_aired_track_ids(conn, limit=3)
    mood = show.get("music_mood")
    track = music_matcher.pick_track(
        conn, mood=mood, avoid_ids=avoid, prefer_tempo=prefer_tempo
    )
    if track is None:
        # last resort: ignore palette entirely (keep the tempo lean).
        track = music_matcher.pick_track(
            conn, avoid_ids=avoid, prefer_tempo=prefer_tempo
        )
    return track


def _finalize_slot(
    conn: sqlite3.Connection,
    slot_id: int,
    final_mp3: Path,
    script: dict[str, Any],
    composition: dict[str, Any],
    *,
    music_track_id: Optional[int] = None,
) -> dict[str, Any]:
    """Write the ready row (audio_path, duration, script, composition_log).

    Shared finisher for the phase-4 track-backed paths — measures duration via
    ffprobe and flips the slot to ``ready`` exactly like the talk path does, also
    mirroring the aired ``music_track_id`` onto the slot for the rotation/now-
    playing views.
    """
    duration = round(ffmpeg_mix.probe_duration(final_mp3))
    rel_audio = str(final_mp3.relative_to(settings.media_dir))
    conn.execute(
        "UPDATE schedule_slots SET status='ready', audio_path=?, duration_sec=?, "
        "script=?, composition_log=?, music_track_id=COALESCE(?, music_track_id), "
        "error=NULL, rendered_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
        (
            rel_audio,
            duration,
            json.dumps(script, ensure_ascii=False),
            json.dumps(composition, ensure_ascii=False),
            music_track_id,
            slot_id,
        ),
    )
    return _get_slot(conn, slot_id)


def _mark_dedication_aired(
    conn: sqlite3.Connection, slot_id: int, intent: dict[str, Any]
) -> None:
    """Record the slot↔song-request join so the post-air hook marks it aired.

    A Director-injected dedication carries ``song_request_id`` (or
    ``pending_song_request_id``) in the slot intent. We ensure the
    ``slot_song_requests`` row exists now — the existing ``memory.post_air_hook``
    flips the request to ``status='aired'`` + ``used_in_slot_id`` once the slot
    actually airs (never at render time, so a re-planned/never-aired slot can't
    falsely consume a request).
    """
    req_id = intent.get("song_request_id") or intent.get("pending_song_request_id")
    if not req_id:
        return
    conn.execute(
        "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) "
        "VALUES (?,?)",
        (slot_id, int(req_id)),
    )


def _music_intro_voiceover(
    conn: sqlite3.Connection,
    slot_id: int,
    slot: dict[str, Any],
    show: dict[str, Any],
    station_ctx: dict[str, Any],
    intent: dict[str, Any],
    track: dict[str, Any],
    work_dir: Path,
    *,
    dry_run: bool,
    night: Optional[dict[str, Any]] = None,
) -> tuple[Optional[Path], dict[str, Any]]:
    """Produce the SHORT DJ intro voiceover for a music_block, or None.

    Real mode: the LLM writes the spoken connective tissue (the Roadhouse host's
    atmospheric intro / back-announce, reading the dedication when the slot
    carries one), capped to ``MUSIC_INTRO_UTTERANCE_CAP`` short utterances; each
    is TTS'd with the show's cast voice and concatenated into ``intro.wav``.

    Dry-run: NO LLM/TTS — a short synthesized placeholder tone stands in for the
    intro so the path is verifiable at zero cost. Returns ``(intro_wav, script)``;
    ``intro_wav`` may be None if no speech was produced (the track airs bare).
    """
    if dry_run:
        intro = work_dir / "intro.wav"
        ffmpeg_mix.synthesize_placeholder_wav(intro, DRY_RUN_INTRO_SECONDS)
        script = {
            "segment_title": f"[dry-run] {show.get('name')} — {track.get('title')}",
            "mode": "dry_run",
            "timeline": [{"kind": "music_solo", "seconds": DRY_RUN_INTRO_SECONDS}],
        }
        return intro, script

    # Real mode: write a short intro script and voice it with the cast DJ voice.
    tips = _select_tips(conn, show, slot_id)
    memory_digest = memory.build_digest(conn)
    # Tell the writer which track is airing + the dedication so the intro is about
    # THIS song; the show.prompt already constrains tone/length.
    music_intent = dict(intent)
    music_intent["now_airing_track"] = {
        "title": track.get("title"),
        "mood": track.get("mood"),
        "genre": track.get("genre"),
    }
    script = asyncio.run(
        llm.write_script(
            station_ctx,
            show,
            tips,
            memory_digest,
            model=station_ctx.get("writer_model"),
            intent=music_intent,
            night=night,
        )
    )
    (work_dir / "script.json").write_text(
        json.dumps(script, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    speeches = _speech_items(script)[:MUSIC_INTRO_UTTERANCE_CAP]
    if not speeches:
        return None, script

    stability = _voice_stability(show)
    wavs: list[Path] = []
    for i, item in enumerate(speeches):
        voice_id = _voice_for_speaker(show, item)
        out = work_dir / f"vo_{i:03d}.wav"
        elevenlabs_tts.render_utterance_wav(
            item, voice_id, out, model_id=settings.ELEVENLABS_TTS_MODEL,
            stability=stability,
        )
        wavs.append(out)
    intro = work_dir / "intro.wav"
    ffmpeg_mix.concat_voiceover(wavs, intro)
    return intro, script


def _render_music_block(
    conn: sqlite3.Connection,
    slot_id: int,
    slot: dict[str, Any],
    show: dict[str, Any],
    station_ctx: dict[str, Any],
    intent: dict[str, Any],
    work_dir: Path,
    final_mp3: Path,
    *,
    dry_run: bool = False,
    phase: Any = None,
    night: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Render a TRACK-BACKED Roadhouse Hour slot: DJ intro + an ACTUAL song.

    1. choose the track (dedication ``intent.track_id`` else least-recently-played
       palette match, avoiding the immediately-previous song);
    2. render a short DJ intro (cast voice) that reads any dedication on air —
       or, in dry-run, a synthesized placeholder intro (no LLM/TTS);
    3. concat [intro] + [library track], each loudnorm'd to the −16 LUFS station
       target, into one slot mp3;
    4. bump the track's least-recently-played rotation stats and record the
       dedication's slot↔request join so it's marked aired post-air.
    composition_log records ``{mode, track_id, track_title, dedication, ...}``.
    """
    prefer_tempo = getattr(phase, "music_tempo", None)
    track = _select_music_track(conn, show, intent, prefer_tempo=prefer_tempo)
    if track is None:
        raise RenderError("music_block: library has no playable track")
    track_file = settings.media_dir / track["path"]
    dedication = intent.get("shoutout")

    intro_wav, script = _music_intro_voiceover(
        conn, slot_id, slot, show, station_ctx, intent, track, work_dir,
        dry_run=dry_run, night=night,
    )

    ffmpeg_mix.mix_track_segment(
        track_file, final_mp3, intro_wav=intro_wav, work_dir=work_dir
    )

    composition = {
        "mode": "dry_run_track" if dry_run else "music_block",
        "show_id": show["id"],
        "show_type": show.get("type"),
        "path": "track_backed",
        "track_id": int(track["id"]),
        "track_title": track.get("title"),
        "track_mood": track.get("mood"),
        "dedication": dedication,
        "had_intro": intro_wav is not None,
        "is_dedication": bool(intent.get("track_id")),
        "bed": None,
    }

    # Rotation bookkeeping: this song just went to air.
    music_matcher.bump_play_stats(conn, int(track["id"]))
    # If this aired a listener's dedication, make sure it gets marked aired.
    _mark_dedication_aired(conn, slot_id, intent)

    return _finalize_slot(
        conn, slot_id, final_mp3, script, composition,
        music_track_id=int(track["id"]),
    )


def _pick_station_ident(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Least-recently-played imported sung ident (role=station_id or jingle).

    Prefers the sung station logos ('The Owl Call', 'Ninety-Nine Point Three',
    the 'Damn Fine' jingle) so a This Is KOWL slot can air a real ident instead
    of a TTS line. Rotates least-recently-played so the same ident isn't repeated
    back-to-back. Returns the track row (file confirmed on disk) or None.
    """
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM music_tracks WHERE status='ready' AND path IS NOT NULL "
            "AND role IN ('station_id','jingle') "
            "ORDER BY (last_played_at IS NOT NULL), last_played_at, RANDOM()"
        ).fetchall()
    ]
    for r in rows:
        if (settings.media_dir / r["path"]).exists():
            return r
    return None


def _render_station_id_with_ident(
    conn: sqlite3.Connection,
    slot_id: int,
    slot: dict[str, Any],
    show: dict[str, Any],
    intent: dict[str, Any],
    final_mp3: Path,
    *,
    dry_run: bool = False,
) -> Optional[dict[str, Any]]:
    """Air an imported sung ident for a station_id slot when one exists.

    Picks the least-recently-played sung ident, loudnorm's it to the station
    target, and uses it AS the slot audio (idents are short pre-normalized
    one-shots — no intro, no bed). Bumps its rotation stats. Returns the ready
    slot dict, or None when no sung ident is available (caller then falls back to
    the existing TTS / dry-run ident path). Works identically in dry-run — a sung
    ident is a library file, so no paid API is involved either way.
    """
    ident = _pick_station_ident(conn)
    if ident is None:
        return None
    ident_file = settings.media_dir / ident["path"]

    # Single library asset → just loudnorm it to the station target (no intro).
    ffmpeg_mix.mix_track_segment(ident_file, final_mp3, intro_wav=None)

    script = {
        "segment_title": ident.get("title") or "This Is KOWL",
        "mode": "dry_run_ident" if dry_run else "sung_ident",
        "timeline": [],
    }
    composition = {
        "mode": "dry_run_ident" if dry_run else "sung_ident",
        "show_id": show["id"],
        "show_type": show.get("type"),
        "path": "sung_ident",
        "track_id": int(ident["id"]),
        "track_title": ident.get("title"),
        "track_role": ident.get("role"),
        "bed": None,
    }
    music_matcher.bump_play_stats(conn, int(ident["id"]))
    return _finalize_slot(
        conn, slot_id, final_mp3, script, composition,
        music_track_id=int(ident["id"]),
    )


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
