"""Free-running Program Director tests (docs/03) — deterministic, NO network.

The Director's wheel/cadence/injection/memory-callback logic is pure Python, so
these run offline at zero API spend. Covered:

  * cadence parsing of the seeded free-form strings → the three cadence kinds;
  * a long planning horizon yields the wheel rhythm: ~3:1 music:talk, NEVER two
    talk back-to-back, NEVER adjacent news/weather, and a min gap between ads;
  * cadence gating fires station_id / weather / news at the right intervals and
    degrades to music otherwise;
  * inject_tip lands a tip in the next PLANNED talk slot and NEVER in a locked
    (rendering/ready) slot; the soft-cap can wake an extra talk break;
  * inject_song_request library-matches → lands the dedication in the next
    PLANNED music slot, or reserves a slot ahead when unmatched;
  * a memory owed-shoutout surfaces into a talk-slot intent and clears after the
    slot airs (the recurring bit resets its last_used_slot too).
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def full_shows(conn):
    """The six Owl Creek shows with their REAL seeded cadence strings + data sources."""
    rows = [
        ("This Is KOWL", "station_id", "every_12_slots", [], 15),
        ("The Roadhouse Hour", "music_block", "every_3_songs", ["song_requests"], 30),
        ("After the Lights Go Out", "talk", "anchor", ["hotline_tips", "song_requests"], 30),
        ("The Midnight Bulletin", "news", "hourly", ["hotline_tips"], 20),
        ("Fog Report", "weather", "every_6_slots", [], 15),
        ("Damn Fine", "commercial", "every_4_slots", [], 15),
    ]
    for name, typ, cad, ds, dur in rows:
        conn.execute(
            "INSERT INTO shows (name, type, voices, prompt, data_sources, cadence, duration_sec) "
            "VALUES (?,?,?,?,?,?,?)",
            (name, typ, json.dumps(["v1"]), "p", json.dumps(ds), cad, dur),
        )
    return conn


def _roles_in_order(conn):
    rows = conn.execute(
        "SELECT s.intent AS intent, sh.type AS type FROM schedule_slots s "
        "JOIN shows sh ON sh.id=s.show_id ORDER BY s.seq"
    ).fetchall()
    from app.services import director

    return [director._slot_role(r["intent"], r["type"]) for r in rows]


# ---------------------------------------------------------------------------
# Cadence parsing (docs/03 §2)
# ---------------------------------------------------------------------------


def test_parse_cadence_maps_the_seeded_strings():
    from app.services.director import parse_cadence

    c0 = parse_cadence("every_12_slots", "station_id")
    assert (c0.kind, c0.n) == ("every_n_slots", 12)
    c1 = parse_cadence("every_6_slots", "weather")
    assert (c1.kind, c1.n) == ("every_n_slots", 6)
    # "every_3_songs" → every 3rd MUSIC slot
    c = parse_cadence("every_3_songs", "music_block")
    assert c.kind == "every_n_of_role" and c.n == 3 and c.role == "MUSIC"
    # "every_4_slots" stays slot-based
    assert parse_cadence("every_4_slots", "commercial").kind == "every_n_slots"
    # hourly ≈ once per 12-slot lap
    ch = parse_cadence("hourly", "news")
    assert (ch.kind, ch.n) == ("every_n_slots", 12)
    # anchor → a ratio quota
    a = parse_cadence("anchor", "talk")
    assert a.kind == "ratio" and 0 < a.target < 1
    # rare → sparse
    assert parse_cadence("rare", "talk").n == 24
    # unknown → a type-appropriate default (never crashes)
    assert parse_cadence("zonk", "weather").kind == "every_n_slots"


# ---------------------------------------------------------------------------
# Wheel rhythm over a long horizon (docs/03 §1–§3)
# ---------------------------------------------------------------------------


def test_long_horizon_has_wheel_rhythm_and_ratio(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 48)
    director.plan(conn)
    roles = _roles_in_order(conn)
    assert len(roles) == 48

    # No two talk back-to-back (MAX_CONSECUTIVE_TALK = 1).
    assert not any(roles[i] == "TALK" and roles[i + 1] == "TALK" for i in range(len(roles) - 1)), roles
    # News/weather never adjacent to each other or a stopset (NEWS_WEATHER_NOT_ADJACENT).
    for i in range(len(roles) - 1):
        if roles[i] in ("NEWS", "WEATHER"):
            assert roles[i + 1] not in ("NEWS", "WEATHER"), (i, roles)
        if roles[i + 1] in ("NEWS", "WEATHER"):
            assert roles[i] not in ("NEWS", "WEATHER", "COMMERCIAL"), (i, roles)

    music = roles.count("MUSIC")
    talk = roles.count("TALK")
    # Roughly a 3:1 music:talk feel (the wheel shape + ratio quota).
    assert talk >= 4
    assert 2.0 <= music / max(1, talk) <= 5.0, (music, talk)


def test_no_two_spoken_segments_back_to_back(conn, full_shows, monkeypatch):
    """A song or ident must bridge every pair of spoken segments — no spoken
    slot (news/weather/commercial/talk) may immediately follow another."""
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 48)
    director.plan(conn)
    roles = _roles_in_order(conn)
    spoken = set(director.SPOKEN_ROLES)
    adjacent = [
        (i, roles[i], roles[i + 1])
        for i in range(len(roles) - 1)
        if roles[i] in spoken and roles[i + 1] in spoken
    ]
    assert not adjacent, adjacent


def test_min_slots_between_ads(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 48)
    director.plan(conn)
    roles = _roles_in_order(conn)
    ad_positions = [i for i, r in enumerate(roles) if r == "COMMERCIAL"]
    for a, b in zip(ad_positions, ad_positions[1:]):
        assert b - a >= director.MIN_SLOTS_BETWEEN_ADS, (ad_positions, roles)


# ---------------------------------------------------------------------------
# Cadence gating + degrade (docs/03 §2–§3)
# ---------------------------------------------------------------------------


def test_station_id_fires_about_once_per_lap(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 36)
    director.plan(conn)
    roles = _roles_in_order(conn)
    ids = [i for i, r in enumerate(roles) if r == "STATION_ID"]
    # every_12_slots over 36 slots → ~3 idents, each ~12 apart.
    assert 2 <= len(ids) <= 4, ids
    for a, b in zip(ids, ids[1:]):
        assert b - a >= 12, ids


def test_news_degrades_to_music_when_not_due(conn, full_shows, monkeypatch):
    """News cadence is hourly (every 12); the wheel hits a NEWS position each lap,
    but on laps where news isn't due that position must NOT be news (degrades)."""
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 36)
    director.plan(conn)
    roles = _roles_in_order(conn)
    news = [i for i, r in enumerate(roles) if r == "NEWS"]
    # Far fewer NEWS than the 3 wheel NEWS-positions would give if it never gated.
    assert len(news) <= 3
    for a, b in zip(news, news[1:]):
        assert b - a >= 12, news


def test_degrades_to_music_when_only_music_show(conn, monkeypatch):
    from app.config import settings
    from app.services import director

    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, duration_sec) "
        "VALUES ('Only Music','music_block', ?, 'p', 30)",
        (json.dumps(["v1"]),),
    )
    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 6)
    appended, _ = director.plan(conn)
    assert appended == 6
    roles = set(_roles_in_order(conn))
    assert roles == {"MUSIC"}


def test_planning_survives_restart_via_derived_counters(conn, full_shows, monkeypatch):
    """Counters are derived from schedule_slots, so a fresh Context (a 'restart')
    continues the rhythm without re-emitting furniture early."""
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 12)
    director.plan(conn)
    first = _roles_in_order(conn)
    # "Restart": build a fresh context off the DB and plan 12 more.
    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)
    full = _roles_in_order(conn)
    assert full[:12] == first  # earlier plan untouched
    assert len(full) == 24
    # Still no back-to-back talk across the seam.
    assert not any(full[i] == "TALK" and full[i + 1] == "TALK" for i in range(len(full) - 1))


# ---------------------------------------------------------------------------
# inject_tip (docs/03 §4)
# ---------------------------------------------------------------------------


def test_inject_tip_lands_in_next_planned_talk_slot(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)

    conn.execute("INSERT INTO tips (text, caller_name, status) VALUES ('the clocks','Mabel','pending')")
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    landed = director.inject_tip(conn, tip_id)
    assert landed is not None

    row = conn.execute("SELECT intent FROM schedule_slots WHERE id=?", (landed,)).fetchone()
    intent = json.loads(row["intent"])
    assert intent["wheel_role"] == "TALK"
    assert tip_id in intent.get("tip_ids", [])
    # slot_tips join recorded
    bound = conn.execute(
        "SELECT 1 FROM slot_tips WHERE slot_id=? AND tip_id=?", (landed, tip_id)
    ).fetchone()
    assert bound is not None


def test_inject_tip_never_lands_in_locked_slot(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)

    # Lock every talk slot up to and including the first one (simulate rendering/ready).
    first_talk = conn.execute(
        "SELECT s.id AS id FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='talk' ORDER BY s.seq LIMIT 1"
    ).fetchone()["id"]
    conn.execute("UPDATE schedule_slots SET status='rendering' WHERE id=?", (first_talk,))

    conn.execute("INSERT INTO tips (text, status) VALUES ('past the lake','pending')")
    tip_id = int(conn.execute("SELECT id FROM tips ORDER BY id DESC").fetchone()["id"])
    landed = director.inject_tip(conn, tip_id)

    assert landed is not None
    assert landed != first_talk  # never the locked one
    locked_status = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (landed,)
    ).fetchone()["status"]
    assert locked_status == "planned"


def test_inject_tip_front_injects_priority_break(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)

    # Several hotline tips in quick succession.
    ids = []
    for i in range(director.TIP_SOFT_CAP + 1):
        conn.execute("INSERT INTO tips (text, status) VALUES (?, 'pending')", (f"tip {i}",))
        tid = int(conn.execute("SELECT id FROM tips ORDER BY id DESC").fetchone()["id"])
        ids.append(tid)
        director.inject_tip(conn, tid)

    slots = [
        dict(r)
        for r in conn.execute("SELECT id, seq, intent FROM schedule_slots").fetchall()
    ]

    def _intent(s):
        return json.loads(s["intent"]) if s["intent"] else {}

    # They batch onto ONE front priority talk break (no back-to-back talk spam).
    prio = [s for s in slots if _intent(s).get("priority")]
    assert len(prio) == 1
    pintent = _intent(prio[0])
    assert pintent["wheel_role"] == "TALK"
    assert pintent["hotline"] is True
    assert set(pintent.get("tip_ids", [])) == set(ids)
    # It jumps to the FRONT of the queue (lower seq than the planned slots) so it
    # airs within a slot or two instead of waiting out the buffer.
    normal_min = min(s["seq"] for s in slots if not _intent(s).get("priority"))
    assert prio[0]["seq"] < normal_min


# ---------------------------------------------------------------------------
# inject_song_request (docs/03 §4)
# ---------------------------------------------------------------------------


def test_inject_song_request_library_match_lands_dedication(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)

    conn.execute(
        "INSERT INTO music_tracks (source, role, title, mood, status, path) "
        "VALUES ('library','track','Lake Song','dreamy','ready','music/lake.mp3')"
    )
    track_id = int(conn.execute("SELECT id FROM music_tracks").fetchone()["id"])
    conn.execute(
        "INSERT INTO song_requests (description, dedication, caller_name, status) "
        "VALUES ('a dreamy lake song','for Earl','Earl','pending')"
    )
    req_id = int(conn.execute("SELECT id FROM song_requests").fetchone()["id"])

    res = director.inject_song_request(conn, req_id)
    assert res["resolution"] == "matched"
    assert res["music_track_id"] == track_id
    assert res["slot_id"] is not None

    # request matched + track recorded
    sr = conn.execute("SELECT status, music_track_id FROM song_requests WHERE id=?", (req_id,)).fetchone()
    assert sr["status"] == "matched"
    assert sr["music_track_id"] == track_id

    slot = conn.execute("SELECT intent, music_track_id FROM schedule_slots WHERE id=?", (res["slot_id"],)).fetchone()
    intent = json.loads(slot["intent"])
    assert intent["wheel_role"] == "MUSIC"
    assert intent["track_id"] == track_id
    assert intent["shoutout"] == "for Earl"
    assert slot["music_track_id"] == track_id
    # slot_song_requests join recorded
    assert conn.execute(
        "SELECT 1 FROM slot_song_requests WHERE slot_id=? AND song_request_id=?",
        (res["slot_id"], req_id),
    ).fetchone() is not None


def test_inject_song_request_unmatched_front_prioritizes(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)
    # No library tracks at all → no match → mark for generation + front-reserve.
    conn.execute(
        "INSERT INTO song_requests (description, dedication, status) "
        "VALUES ('an impossible bespoke track','for Nora','pending')"
    )
    req_id = int(conn.execute("SELECT id FROM song_requests").fetchone()["id"])

    res = director.inject_song_request(conn, req_id)
    assert res["resolution"] == "generating"
    assert res["slot_id"] is not None
    # status uses the schema's on-demand-track state
    assert conn.execute("SELECT status FROM song_requests WHERE id=?", (req_id,)).fetchone()["status"] == "generated"

    slot = conn.execute("SELECT intent FROM schedule_slots WHERE id=?", (res["slot_id"],)).fetchone()
    intent = json.loads(slot["intent"])
    assert intent["wheel_role"] == "MUSIC"
    assert intent["pending_song_request_id"] == req_id
    assert intent.get("shoutout") == "for Nora"
    assert intent.get("priority") is True  # it jumped the queue

    # The reserved slot is at the FRONT — a LOWER seq than the existing (non-
    # priority) music slots — so the dedication airs soon, not at the buffer's end.
    first_music_seq = conn.execute(
        "SELECT s.seq FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='music_block' AND json_extract(s.intent,'$.priority') IS NULL "
        "ORDER BY s.seq LIMIT 1"
    ).fetchone()["seq"]
    reserved_seq = conn.execute(
        "SELECT seq FROM schedule_slots WHERE id=?", (res["slot_id"],)
    ).fetchone()["seq"]
    assert reserved_seq < first_music_seq


def test_inject_song_request_never_touches_locked_slot(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)
    conn.execute(
        "INSERT INTO music_tracks (source, role, title, mood, status, path) "
        "VALUES ('library','track','Lake Song','dreamy','ready','music/lake.mp3')"
    )
    # Lock the first music_block slot.
    first_music = conn.execute(
        "SELECT s.id AS id FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='music_block' ORDER BY s.seq LIMIT 1"
    ).fetchone()["id"]
    conn.execute("UPDATE schedule_slots SET status='ready' WHERE id=?", (first_music,))

    conn.execute("INSERT INTO song_requests (description, status) VALUES ('dreamy','pending')")
    req_id = int(conn.execute("SELECT id FROM song_requests").fetchone()["id"])
    res = director.inject_song_request(conn, req_id)
    assert res["slot_id"] != first_music
    # the locked slot's intent was not mutated with a track
    locked_intent = json.loads(
        conn.execute("SELECT intent FROM schedule_slots WHERE id=?", (first_music,)).fetchone()["intent"]
    )
    assert "track_id" not in locked_intent


# ---------------------------------------------------------------------------
# station_memory callbacks (docs/03 §7)
# ---------------------------------------------------------------------------


def test_owed_shoutout_surfaces_into_talk_and_clears_after_air(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director, memory, playout

    # A caller owed a shoutout + a due recurring bit.
    memory.write_state(
        conn,
        {
            "callers": {"Mabel": {"shoutout_owed": True, "topic": "the clocks"}},
            "running_bits": [
                {"id": "pie", "description": "pie of the week", "last_used_slot": None, "recurrence_target": 5}
            ],
        },
    )

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 12)
    director.plan(conn)

    talk = conn.execute(
        "SELECT s.id AS id, s.intent AS intent FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='talk' ORDER BY s.seq LIMIT 1"
    ).fetchone()
    intent = json.loads(talk["intent"])
    assert "Mabel" in (intent.get("callbacks") or [])
    assert (intent.get("recurring_bit") or {}).get("id") == "pie"

    # Render summary names the caller; air the slot → debts settle.
    conn.execute(
        "UPDATE schedule_slots SET status='ready', script=? WHERE id=?",
        (
            json.dumps({"segment_title": "the clocks", "render_summary": {"summary": "talked to Mabel", "callers": ["Mabel"]}}),
            talk["id"],
        ),
    )
    playout.advance(conn, talk["id"])

    state = memory.read_state(conn)
    assert state["callers"]["Mabel"]["shoutout_owed"] is False
    assert state["callers"]["Mabel"]["last_heard_slot"] is not None
    pie = next(b for b in state["running_bits"] if b["id"] == "pie")
    assert pie["last_used_slot"] is not None


def test_recent_threads_surface_into_talk_intent(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director, memory

    memory.write_state(
        conn,
        {"recent_threads": [{"summary": "the brown shoe", "slot_id": 1}, {"summary": "the lullaby", "slot_id": 2}]},
    )
    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 12)
    director.plan(conn)
    talk = conn.execute(
        "SELECT intent FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='talk' ORDER BY s.seq LIMIT 1"
    ).fetchone()
    intent = json.loads(talk["intent"])
    assert "the lullaby" in (intent.get("recent_threads") or [])


# ---------------------------------------------------------------------------
# Router wiring (injection on intake) — uses the TestClient
# ---------------------------------------------------------------------------


def _seed_client_shows(client):
    shows = [
        ("This Is KOWL", "station_id", "every_12_slots", []),
        ("The Roadhouse Hour", "music_block", "every_3_songs", ["song_requests"]),
        ("After the Lights Go Out", "talk", "anchor", ["hotline_tips", "song_requests"]),
        ("The Midnight Bulletin", "news", "hourly", ["hotline_tips"]),
        ("Fog Report", "weather", "every_6_slots", []),
        ("Damn Fine", "commercial", "every_4_slots", []),
    ]
    for name, typ, cad, ds in shows:
        r = client.post(
            "/api/shows",
            json={"name": name, "type": typ, "voices": ["v1"], "prompt": "p", "data_sources": ds, "cadence": cad},
        )
        assert r.status_code == 201


def test_post_tip_injects_into_planned_talk_slot(client):
    _seed_client_shows(client)
    client.post("/api/director/plan", json={"count": 24})

    r = client.post("/api/tips", json={"text": "the clocks stopped", "caller_name": "Mabel"})
    assert r.status_code == 201
    tip_id = r.json()["id"]

    cw = client.get("/api/director/clock-wheel").json()
    # The tip is present in some planned talk slot's intent (the router parses
    # intent JSON into a dict for the admin view).
    def _intent(s):
        i = s.get("intent")
        if isinstance(i, str):
            return json.loads(i or "{}")
        return i or {}

    found = any(tip_id in _intent(s).get("tip_ids", []) for s in cw["tail"])
    assert found


def test_post_song_request_injects_match(client):
    _seed_client_shows(client)
    client.post("/api/director/plan", json={"count": 24})
    # Register a library track so the request matches.
    client.post(
        "/api/music",
        json={"source": "library", "role": "track", "title": "Lake Song", "mood": "dreamy", "path": "music/lake.mp3"},
    )

    r = client.post(
        "/api/song-requests",
        json={"description": "a dreamy lake song", "dedication": "for Earl", "caller_name": "Earl"},
    )
    assert r.status_code == 201
    assert r.json()["status"] == "matched"
