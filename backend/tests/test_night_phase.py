"""Arc-of-the-night tests — the night phase shapes tone, pacing and tempo.

Pure phase logic + the three integration points it feeds: the Director's pacing
leans, the writer prompt's RIGHT NOW block, and the music tempo lean. The real
clock is never read here — every test passes an explicit hour / phase, so it's
deterministic.
"""

from __future__ import annotations

from datetime import datetime

from app.services import director, llm, music_matcher, night_phase


# ---------------------------------------------------------------------------
# Pure phase logic
# ---------------------------------------------------------------------------


def test_phase_for_hour_maps_the_night():
    assert night_phase.phase_for_hour(2).key == "dead_hours"
    assert night_phase.phase_for_hour(3).key == "dead_hours"
    assert night_phase.phase_for_hour(4).key == "predawn"
    assert night_phase.phase_for_hour(11).key == "daylight"
    assert night_phase.phase_for_hour(15).key == "daylight"
    assert night_phase.phase_for_hour(18).key == "dusk"
    assert night_phase.phase_for_hour(20).key == "evening"
    assert night_phase.phase_for_hour(23).key == "deep_night"
    assert night_phase.phase_for_hour(0).key == "deep_night"
    # full 24h coverage, no gaps.
    assert all(night_phase.phase_for_hour(h) is not None for h in range(24))


def test_dead_hours_are_slow_sparse_and_ad_free():
    dh = night_phase.phase_for_hour(2)
    assert dh.allow_ads is False
    assert dh.music_tempo == "slow"
    # longer music runs + sparser talk than the evening.
    ev = night_phase.phase_for_hour(20)
    assert dh.min_music_between_talk > ev.min_music_between_talk
    assert dh.talk_ratio < ev.talk_ratio
    assert dh.music_ratio > ev.music_ratio


def test_approx_time_phrase_is_fuzzy_and_natural():
    p = night_phase.approx_time_phrase(datetime(2026, 6, 5, 2, 47))
    assert p.startswith("about ")
    assert "small hours" in p  # 2am → nocturnal daypart
    # rounded to 5 minutes.
    assert ":45" in p or ":50" in p


# ---------------------------------------------------------------------------
# Director pacing leans
# ---------------------------------------------------------------------------


def _seed_two_shows(conn):
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, cadence) "
        "VALUES ('After the Lights','talk','[]','p','anchor')"
    )
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, cadence) "
        "VALUES ('Damn Fine','commercial','[]','p','every_4_slots')"
    )


def test_build_context_overlays_phase_leans(conn):
    _seed_two_shows(conn)
    shows = director._enabled_shows(conn)
    dead = night_phase.phase_for_hour(2)

    ctx_neutral = director.build_context(conn, shows)  # no phase → module defaults
    assert ctx_neutral.allow_ads is True
    assert ctx_neutral.min_music_between_talk == director.MIN_MUSIC_BETWEEN_TALK

    ctx_dead = director.build_context(conn, shows, phase=dead)
    assert ctx_dead.allow_ads is False
    assert ctx_dead.min_music_between_talk == dead.min_music_between_talk
    assert ctx_dead.talk_ratio == dead.talk_ratio


def test_dead_hours_block_ad_stopsets(conn):
    _seed_two_shows(conn)
    shows = director._enabled_shows(conn)
    ctx = director.build_context(conn, shows, phase=night_phase.phase_for_hour(2))
    ctx.since_last_ad = 10_000  # plenty of room by the normal floor
    # ...but the dead hours drop ads entirely.
    assert director.spacing_ok("COMMERCIAL", ctx) is False
    # while the evening allows them.
    ctx_eve = director.build_context(conn, shows, phase=night_phase.phase_for_hour(20))
    ctx_eve.since_last_ad = 10_000
    assert director.spacing_ok("COMMERCIAL", ctx_eve) is True


# ---------------------------------------------------------------------------
# Writer prompt — the RIGHT NOW block
# ---------------------------------------------------------------------------


def _ctx():
    return {"name": "KOWL", "on_air_rules": "warmth first", "constraints": "x"}


def _show():
    return {"name": "After the Lights", "type": "talk", "voices": [], "prompt": "host"}


def test_build_messages_includes_right_now_when_night_given():
    night = {
        "time_phrase": "about 2:45 in the small hours",
        "descriptor": "The dead hours — slowest and strangest now.",
        "label": "the dead hours",
    }
    msgs = llm.build_messages(_ctx(), _show(), tips=[], memory_digest="", night=night)
    joined = "\n".join(m["content"] for m in msgs)
    assert "RIGHT NOW" in joined
    assert "2:45 in the small hours" in joined
    assert "dead hours" in joined


def test_build_messages_omits_right_now_without_night():
    msgs = llm.build_messages(_ctx(), _show(), tips=[], memory_digest="")
    assert "RIGHT NOW" not in "\n".join(m["content"] for m in msgs)


# ---------------------------------------------------------------------------
# Music tempo lean
# ---------------------------------------------------------------------------


def _add_track(conn, title, tempo):
    conn.execute(
        "INSERT INTO music_tracks (source, role, title, tempo, status, path) "
        "VALUES ('library','track',?,?,'ready',?)",
        (title, tempo, f"music/{title}.mp3"),
    )


def test_pick_track_prefers_requested_tempo(conn):
    _add_track(conn, "fast_one", "fast")
    _add_track(conn, "slow_one", "slow")
    picked = music_matcher.pick_track(conn, prefer_tempo="slow")
    assert picked is not None and picked["title"] == "slow_one"


def test_pick_track_tempo_is_a_preference_not_a_cage(conn):
    # Only fast tracks exist — a 'slow' lean must still return one (never starve).
    _add_track(conn, "fast_only", "fast")
    picked = music_matcher.pick_track(conn, prefer_tempo="slow")
    assert picked is not None and picked["title"] == "fast_only"
