"""Build Owl Creek Radio's evergreen filler pool — the in-world community
announcements that bridge buffer gaps (PLAN.md §3.5, rung 2 of the gap ladder).

Each evergreen is a short (10-25s) Glassfall community announcement *in the
station voice* — warm, calm, one detail gently wrong, never winking, no real
brands — pre-rendered once and reused forever. The player rotates them
least-recently-played in place of the plain ambient bed, so a buffer gap feels
like radio, not error. Building one costs a little (LLM + TTS); playing it costs
nothing.

Pipeline per seed (real mode):
    1. LLM (WRITER_MODEL via services/llm) writes the announcement, given the
       station's on_air_rules + constraints. → {title, script}
    2. ElevenLabs TTS (services/elevenlabs_tts, eleven_v3) with the evergreen
       voice (default ``2GgC9jfHJU0wTwXDDKck`` — the tp narrator). → WAV
    3. ffmpeg normalize to the station −16 LUFS target (services/ffmpeg_mix). → MP3
    4. write MEDIA_DIR/evergreens/<id>.mp3 + finalize the evergreens row (ready).

Dry-run mode (``--dry-run``) skips ALL LLM/TTS and synthesizes a short ffmpeg
placeholder with script ``[dry-run evergreen] <topic>``, so the whole feature is
verifiable end-to-end with ZERO API spend.

Idempotent by topic (a topic already ``ready`` is skipped unless ``--force``).

    python scripts/make_evergreens.py --dry-run          # zero-cost, build all 18
    python scripts/make_evergreens.py --dry-run --count 3 # just the first 3
    python scripts/make_evergreens.py                     # REAL (LLM + TTS) — costs money
    python scripts/make_evergreens.py --force --voice <id>

This does NOT auto-run on app startup — generation is always explicit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

# Make ``app`` importable whether run from the repo root or from backend/.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# Default evergreen voice: the tp narrator — world-weary, warm, calm. Overridable
# with ``--voice``. (Same id the bible casts for the Midnight Bulletin newsreader.)
DEFAULT_EVERGREEN_VOICE = "2GgC9jfHJU0wTwXDDKck"

# Target spoken length for the placeholder (dry-run) so buffer math is meaningful.
DRY_RUN_SECONDS = 14

# ---------------------------------------------------------------------------
# The seeds — topic -> what it's about (verbatim-in-spirit from the brief/bible).
# ---------------------------------------------------------------------------

SEEDS: list[dict[str, str]] = [
    {
        "topic": "library_buffet",
        "about": "The Glassfall library's all-you-can-read buffet runs through the "
        "weekend; mention, again, that the quiet room is locked from the inside.",
    },
    {
        "topic": "blue_spruce_pie",
        "about": "The Blue Spruce Diner is out of cherry pie until Thursday; the "
        "booth in the back is free if anyone wants it.",
    },
    {
        "topic": "lantern_road_hardware",
        "about": "Lantern Road Hardware — for the lock you didn't know you needed.",
    },
    {
        "topic": "cedar_hollow_savings",
        "about": "Cedar Hollow Savings & Loan — we keep your money and your secrets, "
        "both, at a fair rate.",
    },
    {
        "topic": "halvorsen_sawmill",
        "about": "Halvorsen's Sawmill is hiring for the night shift; we never stop, "
        "so you can sleep.",
    },
    {
        "topic": "sleep_clinic",
        "about": "The Glassfall Sleep Clinic interprets dreams on Tuesdays, by "
        "appointment.",
    },
    {
        "topic": "lost_and_found_shoe",
        "about": "Lost and found: one brown shoe, left foot, found by the lake. "
        "It's been humming.",
    },
    {
        "topic": "power_and_light_streetlights",
        "about": "Cedar Hollow Power & Light wants you to know the streetlights on "
        "Lantern Road are working exactly as intended.",
    },
    {
        "topic": "town_council_mill_vote",
        "about": "The town council holds its zoning vote on the old mill this week.",
    },
    {
        "topic": "blackwater_bridge_closed",
        "about": "The Blackwater bridge is still closed.",
    },
    {
        "topic": "volunteer_fire_controlled_burn",
        "about": "The Volunteer Fire Department has a controlled burn Thursday — "
        "don't be alarmed by the second light over the ridge.",
    },
    {
        "topic": "clocks_253_reminder",
        "about": "A gentle reminder about the clocks on Lantern Road and the 2:53 "
        "hour, reported with total composure.",
    },
    {
        "topic": "courthouse_owl_count",
        "about": "The owl count on the courthouse roof holds at nine, for the ninth "
        "night running.",
    },
    {
        "topic": "station_steps_cat",
        "about": "The cat that comes back each night to the station steps is back "
        "again; we've left out a saucer.",
    },
    {
        "topic": "church_bake_sale",
        "about": "The church is holding a bake sale this weekend.",
    },
    {
        "topic": "school_early_dismissal_fog",
        "about": "School will dismiss early on account of the fog.",
    },
    {
        "topic": "pie_of_the_week",
        "about": "The Blue Spruce's pie of the week — sincere, warm, with one "
        "detail that lands slightly wrong.",
    },
    {
        "topic": "psa_fog_driving",
        "about": "A gentle public-service note about not driving home in the fog.",
    },
]


# ---------------------------------------------------------------------------
# Lazy app imports (after sys.path tweak)
# ---------------------------------------------------------------------------


def _settings():
    from app.config import settings

    return settings


def _connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    from app.db import connect

    return connect(db_path)


def _station_context(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM station_context WHERE id=1").fetchone()
    return dict(row) if row else {}


# ---------------------------------------------------------------------------
# Stage 1 — LLM script (real mode)
# ---------------------------------------------------------------------------


def _build_messages(station_ctx: dict[str, Any], about: str) -> list[dict[str, Any]]:
    """Four-block prompt mirroring services/llm: station system doc + the task.

    We pass the station's ``on_air_rules`` + ``constraints`` and ask for a single
    10-25s community announcement in the station voice, returned as small JSON.
    """
    station_doc = "\n\n".join(
        p
        for p in (
            f"STATION: {station_ctx.get('name','Owl Creek Radio')} "
            f"({station_ctx.get('call_sign','KOWL')})",
            f"SLOGAN: {station_ctx.get('slogan','')}",
            f"CITY/SETTING: {station_ctx.get('city','')}",
            f"MOOD: {station_ctx.get('mood','')}",
            f"ERA: {station_ctx.get('era','')}",
            f"LANGUAGE: {station_ctx.get('language','en')}",
            f"ON-AIR RULES:\n{station_ctx.get('on_air_rules','')}",
            f"CONSTRAINTS:\n{station_ctx.get('constraints','')}",
        )
        if p
    )

    task = (
        "Write ONE evergreen COMMUNITY ANNOUNCEMENT for KOWL — a short notice the "
        "station reads between segments, the way a small-town announcer reads a bake "
        "sale and a power outage in the same calm breath. It must:\n"
        "- be 10-25 seconds spoken (roughly 30-70 words);\n"
        "- be in the VOICE OF THE STATION per the on-air rules above: warm and calm "
        "first, the dread only underneath;\n"
        "- let EXACTLY ONE small detail land gently wrong, reported with total "
        "composure, never explained, never winked at;\n"
        "- be self-contained and timeless (no caller names, no dates, nothing that "
        "ties it to a specific night) so it can air any time, forever;\n"
        "- name no real-world brands, people, or fiction;\n"
        "- end softly, never on a hard button.\n\n"
        f"WHAT THIS ONE IS ABOUT:\n{about}\n\n"
        "Keep any eleven_v3 emotion tags (e.g. [calm], [hushed], [warm]) inline in "
        "the script text. Return ONLY valid JSON, no markdown fence:\n"
        '{ "title": "a short 2-5 word in-world title", '
        '"script": "the spoken announcement, tags inline" }'
    )

    return [
        {"role": "system", "content": station_doc},
        {"role": "user", "content": task},
    ]


def _write_script(station_ctx: dict[str, Any], about: str) -> dict[str, str]:
    """Call the writer model and return {title, script} (real mode)."""
    from app.services import llm

    messages = _build_messages(station_ctx, about)
    data = asyncio.run(
        llm.chat_json(messages, model=station_ctx.get("writer_model"), temperature=0.9)
    )
    script = (data.get("script") or "").strip()
    title = (data.get("title") or "").strip() or "A word from town"
    if not script:
        raise RuntimeError("writer model returned an empty evergreen script")
    return {"title": title, "script": script}


# ---------------------------------------------------------------------------
# Stage 2/3 — TTS + normalize (real mode) / placeholder (dry-run)
# ---------------------------------------------------------------------------


def _render_real_audio(script: str, voice_id: str, out_mp3: Path, work_dir: Path) -> int:
    """TTS the script → WAV, then loudnorm to the station −16 LUFS MP3. Returns dur."""
    from app.services import elevenlabs_tts, ffmpeg_mix

    work_dir.mkdir(parents=True, exist_ok=True)
    vo_wav = work_dir / "vo.wav"
    elevenlabs_tts.render_utterance_wav({"text": script}, voice_id, vo_wav)
    # Single-input concat normalizes the WAV to the canonical 48k/stereo format,
    # then mix_voice_only applies the shared two-pass −16 LUFS loudnorm → MP3.
    norm_wav = work_dir / "voiceover.wav"
    ffmpeg_mix.concat_voiceover([vo_wav], norm_wav)
    ffmpeg_mix.mix_voice_only(norm_wav, out_mp3)
    return round(ffmpeg_mix.probe_duration(out_mp3))


def _render_placeholder_audio(out_mp3: Path, seconds: int = DRY_RUN_SECONDS) -> int:
    """Dry-run: synthesize a short ambient placeholder via the existing ffmpeg
    placeholder synth (no LLM/TTS). Returns the measured duration."""
    from app.services import ffmpeg_mix

    ffmpeg_mix.synthesize_placeholder(out_mp3, seconds)
    return round(ffmpeg_mix.probe_duration(out_mp3)) or seconds


# ---------------------------------------------------------------------------
# Per-seed orchestration (ensure-style — used by the CLI and by tests)
# ---------------------------------------------------------------------------


def ensure_evergreen(
    conn: sqlite3.Connection,
    seed: dict[str, str],
    *,
    voice_id: str = DEFAULT_EVERGREEN_VOICE,
    dry_run: bool = False,
    force: bool = False,
    station_ctx: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Build (or reuse) one evergreen for ``seed`` and return a small result dict.

    Idempotent by ``seed['topic']``: an already-``ready`` topic is skipped unless
    ``force``. The row is reserved (``generating``) up front so the renderer knows
    its ``<id>.mp3`` path before audio exists; on success it's finalized ``ready``,
    on failure marked ``failed``.
    """
    from app.services import evergreens as ev

    topic = seed["topic"]
    existing = ev.get_by_topic(conn, topic)
    if existing and existing.get("status") == "ready" and not force:
        return {"topic": topic, "action": "skipped", "id": existing["id"]}

    settings = _settings()
    if station_ctx is None:
        station_ctx = _station_context(conn)

    eid = ev.reserve(conn, topic=topic, voice_id=voice_id)
    out_mp3 = settings.media_dir / "evergreens" / f"{eid}.mp3"
    work_dir = settings.media_dir / "evergreens" / f"render_{eid}"

    try:
        if dry_run:
            title = f"[dry-run] {topic}"
            script = f"[dry-run evergreen] {topic}"
            duration = _render_placeholder_audio(out_mp3)
        else:
            written = _write_script(station_ctx, seed["about"])
            title = written["title"]
            script = written["script"]
            duration = _render_real_audio(script, voice_id, out_mp3, work_dir)

        rel = str(out_mp3.relative_to(settings.media_dir))
        ev.finalize(
            conn,
            eid,
            title=title,
            script=script,
            voice_id=voice_id,
            audio_path=rel,
            duration_sec=duration,
        )
        return {
            "topic": topic,
            "action": "forced" if (existing and force) else "created",
            "id": eid,
            "duration_sec": duration,
        }
    except Exception as exc:  # noqa: BLE001 — record on the row, surface to caller
        ev.mark_failed(conn, eid, str(exc))
        return {"topic": topic, "action": "failed", "id": eid, "error": str(exc)[:300]}


def ensure_pool(
    conn: sqlite3.Connection,
    *,
    voice_id: str = DEFAULT_EVERGREEN_VOICE,
    dry_run: bool = False,
    force: bool = False,
    count: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Build the whole pool (or the first ``count`` seeds). Returns per-seed results."""
    seeds = SEEDS[:count] if count else SEEDS
    station_ctx = _station_context(conn)
    results: list[dict[str, Any]] = []
    for seed in seeds:
        results.append(
            ensure_evergreen(
                conn,
                seed,
                voice_id=voice_id,
                dry_run=dry_run,
                force=force,
                station_ctx=station_ctx,
            )
        )
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the Owl Creek Radio evergreen filler pool."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="skip ALL LLM/TTS; synthesize ffmpeg placeholders (zero API cost)",
    )
    parser.add_argument(
        "--count", type=int, default=None, help="only build the first N seeds"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="regenerate topics that already exist (otherwise idempotent)",
    )
    parser.add_argument(
        "--voice",
        default=DEFAULT_EVERGREEN_VOICE,
        help=f"ElevenLabs voice id (default {DEFAULT_EVERGREEN_VOICE})",
    )
    args = parser.parse_args()

    from app.init_db import init_db

    init_db()
    conn = _connect()
    try:
        results = ensure_pool(
            conn,
            voice_id=args.voice,
            dry_run=args.dry_run,
            force=args.force,
            count=args.count,
        )
    finally:
        conn.close()

    summary = {
        "mode": "dry_run" if args.dry_run else "real",
        "voice": args.voice,
        "built": sum(1 for r in results if r["action"] in ("created", "forced")),
        "skipped": sum(1 for r in results if r["action"] == "skipped"),
        "failed": sum(1 for r in results if r["action"] == "failed"),
        "results": results,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
