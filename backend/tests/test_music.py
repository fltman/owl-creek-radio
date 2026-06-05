"""Phase-4 music tests — REAL MUSIC ON AIR, fully offline.

Covers:
  * a ``music_block`` slot renders TRACK-BACKED (composition_log.track_id set,
    audio exists on disk, duration > 0);
  * a Director-injected dedication (``intent.track_id``) airs THAT exact track and
    the bound song request is marked ``aired`` after the slot airs;
  * rotation does not repeat the immediately-previous track (least-recently-played);
  * a ``station_id`` slot uses an imported sung ident when one is present;
  * ``match_for_request`` picks a tonally-appropriate track for sample descriptions;
  * the paid on-demand generation path is NEVER invoked under dry-run.

No network: tests run with ``RENDER_DRY_RUN`` (real ffmpeg, no LLM/TTS/Music) or
monkeypatch TTS. The DJ/intro never hits OpenRouter/ElevenLabs.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

# Real library tracks copied into each test's temp media dir so the renderer's
# on-disk file checks pass. (filename, role, title, mood, genre)
_LIB = [
    ("black_lake.mp3", "track", "Black Lake", "eerie", "slow surf"),
    ("lantern_road.mp3", "track", "Lantern Road", "dreamy", "dream pop"),
    ("cherry_pie_at_three.mp3", "track", "Cherry Pie at Three", "melancholy", "noir torch jazz"),
    ("cedar_rain.mp3", "track", "Cedar & Rain", "hypnotic", "minimalist piano cello"),
    ("the_owl_call.mp3", "station_id", "The Owl Call", "eerie", "a cappella ident"),
]

_REAL_MEDIA = Path(__file__).resolve().parent.parent / "data" / "media" / "music" / "imports"


@pytest.fixture()
def music_lib(conn):
    """Copy real library mp3s into the temp media dir + register them.

    Returns ``{title: track_id}``. Skips cleanly if the source library files are
    not present (so the suite still runs on a machine without the imports).
    """
    from app.config import settings

    dst_dir = settings.media_dir / "music" / "imports"
    dst_dir.mkdir(parents=True, exist_ok=True)

    ids: dict[str, int] = {}
    for fname, role, title, mood, genre in _LIB:
        src = _REAL_MEDIA / fname
        if not src.exists():
            pytest.skip(f"library asset missing: {src}")
        shutil.copy(src, dst_dir / fname)
        cur = conn.execute(
            "INSERT INTO music_tracks (source, role, title, mood, genre, path, status) "
            "VALUES ('library', ?, ?, ?, ?, ?, 'ready')",
            (role, title, mood, genre, f"music/imports/{fname}"),
        )
        ids[title] = int(cur.lastrowid)
    return ids


@pytest.fixture()
def roadhouse_show(conn):
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, data_sources, duration_sec, music_mood) "
        "VALUES ('The Roadhouse Hour','music_block', ?, 'spin the slow ones', ?, 1200, 'eerie')",
        (json.dumps(["K6gcNUtRvrxrpoUTPMU9"]), json.dumps(["song_requests"])),
    )
    return int(conn.execute("SELECT id FROM shows WHERE type='music_block'").fetchone()["id"])


@pytest.fixture()
def kowl_id_show(conn):
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, duration_sec) "
        "VALUES ('This Is KOWL','station_id', ?, 'the tower speaks', 15)",
        (json.dumps(["zdUFXgsZFbjJTMu3xg7s"]),),
    )
    return int(conn.execute("SELECT id FROM shows WHERE type='station_id'").fetchone()["id"])


def _insert_slot(conn, show_id, seq, intent=None, music_track_id=None) -> int:
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status, music_track_id) "
        "VALUES (?, ?, ?, 'planned', ?)",
        (seq, show_id, json.dumps(intent) if intent is not None else None, music_track_id),
    )
    return int(conn.execute("SELECT id FROM schedule_slots ORDER BY id DESC LIMIT 1").fetchone()["id"])


# ---------------------------------------------------------------------------
# 1. music_block renders TRACK-BACKED
# ---------------------------------------------------------------------------


def test_music_block_renders_track_backed(conn, music_lib, roadhouse_show, monkeypatch):
    """A music_block slot airs a REAL song, not voice-only (dry-run, no APIs)."""
    from app.config import settings
    from app.services import renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)
    # Guard: dry-run must never reach the writer or TTS.
    def boom(*a, **k):  # pragma: no cover
        raise AssertionError("dry-run track-backed render must not call LLM/TTS")

    monkeypatch.setattr(renderer.llm, "write_script", boom)
    monkeypatch.setattr(renderer.elevenlabs_tts, "render_utterance_wav", boom)

    slot_id = _insert_slot(conn, roadhouse_show, 1.0)
    updated = renderer.render_slot_sync(conn, slot_id)

    assert updated["status"] == "ready"
    comp = json.loads(updated["composition_log"])
    assert comp["path"] == "track_backed"
    assert comp["mode"] == "dry_run_track"
    assert comp["track_id"] in music_lib.values()
    assert comp["track_title"]  # a real song was chosen
    # The slot mirrors the aired track id and has real, measured duration.
    assert updated["music_track_id"] == comp["track_id"]
    assert updated["duration_sec"] and updated["duration_sec"] > 0
    assert (settings.media_dir / "slots" / f"{slot_id}.mp3").exists()


def test_music_block_real_mode_djs_over_track(conn, music_lib, roadhouse_show, monkeypatch):
    """Real-mode music_block: LLM writes a short intro, TTS voices it, then the
    library song plays — all without network (writer + TTS are mocked)."""
    from app.config import settings
    from app.services import renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", False)

    intro_script = {
        "segment_title": "Roadhouse — out past the lake",
        "timeline": [
            {"kind": "speech", "speaker": "Host", "emotion": "[smoky]",
             "text": "[smoky] Fog on the roadhouse glass tonight. Here's one to sink into."},
            # extra utterances beyond the cap must be dropped:
            {"kind": "speech", "speaker": "Host", "emotion": "[hushed]", "text": "[hushed] two"},
            {"kind": "speech", "speaker": "Host", "emotion": "[hushed]", "text": "[hushed] three"},
        ],
    }

    async def fake_write_script(*a, **k):
        return intro_script

    calls: list = []

    def fake_tts(item, voice_id, out_path, model_id=None, **kwargs):
        calls.append(voice_id)
        # a tiny real WAV so the ffmpeg concat has something to ingest.
        renderer.ffmpeg_mix.synthesize_placeholder_wav(out_path, 1.0)
        return out_path

    monkeypatch.setattr(renderer.llm, "write_script", fake_write_script)
    monkeypatch.setattr(renderer.elevenlabs_tts, "render_utterance_wav", fake_tts)
    # The paid Music compose must never be reached on this path.
    monkeypatch.setattr(
        renderer.ffmpeg_mix, "mix_with_bed",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no bed mix on music_block")),
    )

    slot_id = _insert_slot(conn, roadhouse_show, 1.0)
    updated = renderer.render_slot_sync(conn, slot_id)

    assert updated["status"] == "ready"
    comp = json.loads(updated["composition_log"])
    assert comp["mode"] == "music_block"
    assert comp["path"] == "track_backed"
    assert comp["had_intro"] is True
    assert comp["track_id"] in music_lib.values()
    # Intro utterances capped to MUSIC_INTRO_UTTERANCE_CAP (the DJ speaks little).
    assert len(calls) == renderer.MUSIC_INTRO_UTTERANCE_CAP
    assert calls == ["K6gcNUtRvrxrpoUTPMU9", "K6gcNUtRvrxrpoUTPMU9"]
    # Segment = intro + a full song, so it's clearly longer than the intro alone.
    assert updated["duration_sec"] and updated["duration_sec"] > 5


# ---------------------------------------------------------------------------
# 2. dedication airs the EXACT track + marks the request aired
# ---------------------------------------------------------------------------


def test_dedication_airs_exact_track_and_marks_aired(
    conn, music_lib, roadhouse_show, monkeypatch
):
    from app.config import settings
    from app.services import playout, renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)

    ded_track_id = music_lib["Cherry Pie at Three"]  # a melancholy noir track
    # A song request matched to that track.
    conn.execute(
        "INSERT INTO song_requests (description, dedication, caller_name, status, music_track_id) "
        "VALUES ('something sad and slow', 'for Margaret out past the lake', 'Margaret', 'matched', ?)",
        (ded_track_id,),
    )
    req_id = int(conn.execute("SELECT id FROM song_requests").fetchone()["id"])

    # The show's palette is 'eerie', NOT melancholy — so only the explicit
    # dedication can make Cherry Pie air, proving track_id wins over palette.
    intent = {
        "wheel_role": "MUSIC",
        "track_id": ded_track_id,
        "shoutout": "for Margaret out past the lake",
        "song_request_id": req_id,
    }
    slot_id = _insert_slot(conn, roadhouse_show, 1.0, intent=intent, music_track_id=ded_track_id)

    updated = renderer.render_slot_sync(conn, slot_id)
    comp = json.loads(updated["composition_log"])
    assert comp["track_id"] == ded_track_id
    assert comp["track_title"] == "Cherry Pie at Three"
    assert comp["is_dedication"] is True
    assert comp["dedication"] == "for Margaret out past the lake"

    # The slot↔request join exists so the post-air hook can settle it.
    join = conn.execute(
        "SELECT 1 FROM slot_song_requests WHERE slot_id=? AND song_request_id=?",
        (slot_id, req_id),
    ).fetchone()
    assert join is not None

    # Air it → request flips to 'aired' with used_in_slot_id.
    conn.execute("UPDATE schedule_slots SET status='ready' WHERE id=?", (slot_id,))
    playout.advance(conn, slot_id)
    sr = conn.execute(
        "SELECT status, used_in_slot_id FROM song_requests WHERE id=?", (req_id,)
    ).fetchone()
    assert sr["status"] == "aired"
    assert sr["used_in_slot_id"] == slot_id


# ---------------------------------------------------------------------------
# 3. rotation never repeats the immediately-previous track
# ---------------------------------------------------------------------------


def test_rotation_avoids_immediate_repeat(conn, music_lib, roadhouse_show, monkeypatch):
    from app.config import settings
    from app.services import playout, renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)

    aired: list[int] = []
    for i in range(6):
        slot_id = _insert_slot(conn, roadhouse_show, float(i + 1))
        renderer.render_slot_sync(conn, slot_id)
        # air it so _recent_aired_track_ids() sees the previous song.
        conn.execute("UPDATE schedule_slots SET status='ready' WHERE id=?", (slot_id,))
        playout.advance(conn, slot_id)
        tid = conn.execute(
            "SELECT music_track_id FROM schedule_slots WHERE id=?", (slot_id,)
        ).fetchone()["music_track_id"]
        aired.append(int(tid))

    # No song airs twice in a row (least-recently-played + avoid-previous).
    assert all(aired[i] != aired[i + 1] for i in range(len(aired) - 1)), aired
    # And rotation actually visited more than one track.
    assert len(set(aired)) > 1


# ---------------------------------------------------------------------------
# 4. station_id uses an imported sung ident when present
# ---------------------------------------------------------------------------


def test_station_id_uses_imported_ident(conn, music_lib, kowl_id_show, monkeypatch):
    from app.config import settings
    from app.services import renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)
    # Guard: must not fall through to the TTS ident path (a sung ident exists).
    def boom(*a, **k):  # pragma: no cover
        raise AssertionError("station_id should use the sung ident, not TTS")

    monkeypatch.setattr(renderer.elevenlabs_tts, "render_utterance_wav", boom)

    slot_id = _insert_slot(conn, kowl_id_show, 1.0)
    updated = renderer.render_slot_sync(conn, slot_id)

    comp = json.loads(updated["composition_log"])
    assert comp["mode"] == "dry_run_ident"
    assert comp["path"] == "sung_ident"
    assert comp["track_id"] == music_lib["The Owl Call"]
    assert updated["status"] == "ready"
    assert updated["duration_sec"] and updated["duration_sec"] > 0
    assert (settings.media_dir / "slots" / f"{slot_id}.mp3").exists()


def test_station_id_falls_back_to_tts_without_ident(conn, kowl_id_show, monkeypatch):
    """With NO sung ident in the library, station_id uses the TTS ident path."""
    from app.config import settings
    from app.services import renderer

    # No music_lib fixture here → no station_id/jingle tracks exist.
    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)

    slot_id = _insert_slot(conn, kowl_id_show, 1.0)
    updated = renderer.render_slot_sync(conn, slot_id)
    comp = json.loads(updated["composition_log"])
    # Generic dry-run placeholder path (the TTS-ident path's dry-run stand-in),
    # NOT the sung-ident path.
    assert comp["mode"] == "dry_run"
    assert comp.get("path") == "dry_run_placeholder"
    assert updated["status"] == "ready"


# ---------------------------------------------------------------------------
# 5. match_for_request picks a tonally-appropriate track
# ---------------------------------------------------------------------------


def test_match_for_request_is_tonal_and_deterministic(conn, music_lib):
    from app.services import music_matcher

    cases = [
        ("something eerie and spooky, a slow surf instrumental", "Black Lake"),
        ("a sad melancholy torch jazz ballad for a lost love", "Cherry Pie at Three"),
        ("play me a dreamy dream pop song", "Lantern Road"),
    ]
    for desc, expected in cases:
        got = music_matcher.match_for_request(conn, {"description": desc})
        assert got is not None
        assert got["title"] == expected, (desc, got["title"])

    # An explicit title in the request beats the mood heuristic.
    got = music_matcher.match_for_request(
        conn, {"title": "Cedar & Rain", "description": ""}
    )
    assert got["title"] == "Cedar & Rain"

    # Deterministic: identical input → identical pick.
    a = music_matcher.match_for_request(conn, {"description": "eerie slow surf"})
    b = music_matcher.match_for_request(conn, {"description": "eerie slow surf"})
    assert a["id"] == b["id"]


def test_match_for_request_falls_back_when_nothing_scores(conn, music_lib):
    """A vague request still airs *something* (least-recently-played fallback)."""
    from app.services import music_matcher

    got = music_matcher.match_for_request(conn, {"description": "just put anything on"})
    assert got is not None
    assert got["role"] == "track"


# ---------------------------------------------------------------------------
# 6. on-demand generation is NEVER invoked under dry-run
# ---------------------------------------------------------------------------


def test_fulfill_never_generates_under_dry_run(client, conn, monkeypatch):
    """With NO library track + dry-run on, /fulfill must not touch the paid API."""
    from app.config import settings
    from app.routers import music as music_router
    from app.services import elevenlabs_music

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)

    # Hard tripwires: neither the compose call nor the background worker may run.
    def boom_compose(*a, **k):  # pragma: no cover
        raise AssertionError("paid ElevenLabs Music compose called under dry-run")

    def boom_worker(*a, **k):  # pragma: no cover
        raise AssertionError("generation background task scheduled under dry-run")

    monkeypatch.setattr(elevenlabs_music, "compose", boom_compose)
    monkeypatch.setattr(music_router, "_run_generation", boom_worker)

    # An unmatchable request (the library is empty in this test).
    r = client.post(
        "/api/song-requests",
        json={"description": "a brand new song that exists nowhere"},
    )
    assert r.status_code == 201
    req_id = r.json()["id"]

    resp = client.post(f"/api/song-requests/{req_id}/fulfill")
    # Guarded: no match + generation disabled → 503, request left pending.
    assert resp.status_code == 503
    got = client.get(f"/api/song-requests/{req_id}").json()
    assert got["status"] == "pending"
    # No 'generating' elevenlabs track was created.
    tracks = client.get("/api/music", params={"source": "elevenlabs"}).json()
    assert tracks == []


def test_compose_guard_raises_under_dry_run(monkeypatch, tmp_path):
    """The compose() guard itself refuses to run under dry-run / disabled."""
    from app.config import settings
    from app.services import elevenlabs_music

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)
    with pytest.raises(elevenlabs_music.MusicGenerationDisabled):
        elevenlabs_music.compose("a track", 30000, tmp_path / "x.mp3")

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", False)
    monkeypatch.setattr(settings, "MUSIC_GEN_ENABLED", False)
    with pytest.raises(elevenlabs_music.MusicGenerationDisabled):
        elevenlabs_music.compose("a track", 30000, tmp_path / "x.mp3")


def test_fulfill_generates_when_enabled(client, conn, monkeypatch):
    """When enabled (prod), an unmatched request DOES queue a guarded generation."""
    from app.config import settings
    from app.routers import song_requests as sr_router

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", False)
    monkeypatch.setattr(settings, "MUSIC_GEN_ENABLED", True)

    # Stub the background worker so no real API fires; assert it WAS scheduled.
    scheduled: list[tuple] = []
    monkeypatch.setattr(
        sr_router, "_run_generation", lambda *a, **k: scheduled.append(a)
    )

    r = client.post(
        "/api/song-requests", json={"description": "a totally novel late-night tune"}
    )
    req_id = r.json()["id"]
    resp = client.post(f"/api/song-requests/{req_id}/fulfill")
    assert resp.status_code == 200
    body = resp.json()
    assert body["resolution"] == "generating"
    assert body["music_track_id"] is not None
    # A 'generating' elevenlabs track row exists and the worker was queued.
    track = client.get(f"/api/music/{body['music_track_id']}").json()
    assert track["source"] == "elevenlabs"
    assert track["status"] == "generating"
    assert scheduled, "generation worker was not scheduled"
