"""Renderer test with LLM/TTS/ffmpeg fully mocked (no network, no ffmpeg).

Proves the talk-only render path: script JSON → per-utterance "TTS" → voiceover
concat → voice-only mix (no music bed) → slot becomes 'ready' with audio_path +
duration + script + composition_log, and tips bound to the slot are marked used.
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture()
def talk_show(conn):
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, data_sources, duration_sec) "
        "VALUES ('After the Lights Go Out','talk', ?, 'host the night', ?, 240)",
        (json.dumps(["EXAVITQu4vr4xnSDxMaL"]), json.dumps(["hotline_tips"])),
    )
    return int(conn.execute("SELECT id FROM shows").fetchone()["id"])


def test_render_talk_slot_voice_only(conn, talk_show, monkeypatch, tmp_path):
    from app.services import renderer

    # A tip the talk segment should consume.
    conn.execute(
        "INSERT INTO tips (topic, text, status) VALUES ('clocks','the clocks stopped at 2:53','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])

    # A planned talk slot.
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status) VALUES (1.0, ?, 'planned')",
        (talk_show,),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])

    script = {
        "segment_title": "After the Lights — the clocks",
        "music": None,
        "timeline": [
            {"kind": "speech", "speaker": "Host", "emotion": "[hushed]",
             "text": "[hushed] It's 3am in the pines, and the coffee's gone cold."},
            {"kind": "speech", "speaker": "Host", "emotion": "[curious]",
             "text": "[curious] A listener says the clocks stopped at 2:53."},
        ],
    }

    # --- Mock the writer (no OpenRouter call) ---
    async def fake_write_script(*a, **k):
        return script

    monkeypatch.setattr(renderer.llm, "write_script", fake_write_script)

    # --- Mock TTS: write a tiny placeholder WAV per utterance ---
    def fake_render_utterance(item, voice_id, out_path, model_id=None, **kwargs):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"RIFFmockwav")
        return out_path

    monkeypatch.setattr(
        renderer.elevenlabs_tts, "render_utterance_wav", fake_render_utterance
    )

    # --- Mock ffmpeg concat + voice-only mix + duration ---
    def fake_concat(wavs, out_path, pad_dur=0.25):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"voiceover")
        return out_path

    def fake_mix_voice_only(voiceover_wav, out_mp3):
        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        out_mp3.write_bytes(b"finalmp3")
        return out_mp3

    monkeypatch.setattr(renderer.ffmpeg_mix, "concat_voiceover", fake_concat)
    monkeypatch.setattr(renderer.ffmpeg_mix, "mix_voice_only", fake_mix_voice_only)
    monkeypatch.setattr(renderer.ffmpeg_mix, "probe_duration", lambda p: 42.0)

    # Guard: the talk-only path must NOT call mix_with_bed (no paid music).
    def boom(*a, **k):  # pragma: no cover
        raise AssertionError("talk-only render must not mix a music bed")

    monkeypatch.setattr(renderer.ffmpeg_mix, "mix_with_bed", boom)

    # Robust to an inherited RENDER_DRY_RUN=true env: this test exercises the REAL
    # render path, so force dry-run off on the settings the renderer reads.
    monkeypatch.setattr("app.config.settings.RENDER_DRY_RUN", False, raising=False)

    updated = renderer.render_slot_sync(conn, slot_id)

    assert updated["status"] == "ready"
    assert updated["audio_path"] == f"slots/{slot_id}.mp3"
    assert updated["duration_sec"] == 42
    comp = json.loads(updated["composition_log"])
    assert comp["path"] == "voice_only"
    assert comp["bed"] is None
    assert comp["utterances"] == 2

    # The final mp3 file exists in the temp media dir.
    from app.config import settings

    assert (settings.media_dir / "slots" / f"{slot_id}.mp3").exists()

    # The tip got bound to the slot and is consumed only after airing; here it is
    # at least bound for audit.
    bound = conn.execute(
        "SELECT tip_id FROM slot_tips WHERE slot_id=?", (slot_id,)
    ).fetchall()
    assert any(r["tip_id"] == tip_id for r in bound)


def test_render_then_air_marks_tip_used(conn, talk_show, monkeypatch):
    """After airing via playout.advance, bound tips flip to 'used'."""
    from app.services import playout, renderer

    conn.execute(
        "INSERT INTO tips (topic, text, status) VALUES ('lake','word from past the lake','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status, script) "
        "VALUES (5.0, ?, 'ready', ?)",
        (talk_show, json.dumps({"segment_title": "x", "timeline": []})),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])
    conn.execute(
        "INSERT INTO slot_tips (slot_id, tip_id) VALUES (?,?)", (slot_id, tip_id)
    )

    # advance(finished=slot) airs it + runs the post-air hook.
    result = playout.advance(conn, slot_id)
    # nothing else ready → fallback returned
    assert result["is_fallback"] is True

    aired = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()["status"]
    assert aired == "aired"
    tip_status = conn.execute(
        "SELECT status FROM tips WHERE id=?", (tip_id,)
    ).fetchone()["status"]
    assert tip_status == "used"


def test_render_tolerates_free_text_string_intent(conn, talk_show, monkeypatch):
    """A manual slot's free-text string intent (e.g. the 'Render & play now'
    button) is JSON-encoded by the slots router and round-trips back to a str —
    the renderer must coerce it to {} and not call .get() on a string (500)."""
    from app.services import renderer

    async def fake_write_script(*a, **k):
        return {
            "segment_title": "x",
            "music": None,
            "timeline": [{"kind": "speech", "speaker": "Host", "text": "hello night."}],
        }

    monkeypatch.setattr(renderer.llm, "write_script", fake_write_script)
    monkeypatch.setattr(
        renderer.elevenlabs_tts, "render_utterance_wav",
        lambda item, vid, out, model_id=None, **kw: (out.parent.mkdir(parents=True, exist_ok=True), out.write_bytes(b"w"), out)[-1],
    )
    monkeypatch.setattr(
        renderer.ffmpeg_mix, "concat_voiceover",
        lambda wavs, out, pad_dur=0.25: (out.parent.mkdir(parents=True, exist_ok=True), out.write_bytes(b"v"), out)[-1],
    )
    monkeypatch.setattr(
        renderer.ffmpeg_mix, "mix_voice_only",
        lambda vo, out: (out.parent.mkdir(parents=True, exist_ok=True), out.write_bytes(b"m"), out)[-1],
    )
    monkeypatch.setattr(renderer.ffmpeg_mix, "probe_duration", lambda p: 30.0)
    monkeypatch.setattr("app.config.settings.RENDER_DRY_RUN", False, raising=False)

    # The slots router stores intent as json.dumps(intent); for a STRING intent
    # this is a JSON string literal that parses back to a str, not a dict.
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status) VALUES (9.0, ?, ?, 'planned')",
        (talk_show, json.dumps("Manual: render and play this show now.")),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots ORDER BY id DESC LIMIT 1").fetchone()["id"])

    updated = renderer.render_slot_sync(conn, slot_id)
    assert updated["status"] == "ready"
