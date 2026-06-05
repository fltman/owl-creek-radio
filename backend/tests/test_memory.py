"""Phase-6 station memory / continuity tests (docs/03 §7) — NO network.

Everything here is deterministic: the Director/memory logic is pure Python and
the post-air recap is HEURISTIC (no LLM), so verification is cost-free. Covered:

  * a caller tip/song-request upserts ``callers[name]`` on intake (remembered
    callers) and a shoutout sets the owed debt;
  * after a talk slot airs, an ``aired`` event + a ``recent_threads`` entry are
    written, the bound caller's ``last_heard_slot`` advances + ``mention_count``
    bumps, and an owed shoutout clears;
  * a music slot's recap names the track + dedication (heuristic, no LLM);
  * a seeded running bit becomes due after ``recurrence_target`` slots, surfaces
    into a talk intent, and resets ``last_used_slot`` after that slot airs;
  * ``build_digest`` includes callers + recent_threads + the active bit + pending;
  * the deep ``merge_state`` (PUT /memory) merges without clobbering siblings.
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def full_shows(conn):
    """The six Owl Creek shows with REAL seeded cadences + data sources."""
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


def _talk_show_id(conn) -> int:
    return int(conn.execute("SELECT id FROM shows WHERE type='talk'").fetchone()["id"])


# ===========================================================================
# 1) Remembered callers on intake (docs/03 §7)
# ===========================================================================


def test_caller_tip_upserts_caller_record(conn, full_shows):
    from app.services import director, memory

    conn.execute(
        "INSERT INTO tips (topic, text, caller_name, status) "
        "VALUES ('the lake','past the lake','Ruth','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    director.inject_tip(conn, tip_id)

    callers = memory.read_state(conn).get("callers") or {}
    assert "Ruth" in callers
    assert callers["Ruth"]["mention_count"] == 1
    assert callers["Ruth"]["topic"] == "the lake"
    # A plain tip owes no shoutout.
    assert callers["Ruth"].get("shoutout_owed") in (None, False)


def test_shoutout_intake_owes_a_shoutout(conn, full_shows):
    """A shoutout names a caller we now OWE a mention (build_intent schedules it)."""
    from app.services import director, memory

    # The hotline client-tool stamps topic='shoutout' for an add_shoutout.
    conn.execute(
        "INSERT INTO tips (topic, text, caller_name, status) "
        "VALUES ('shoutout','say hi to Walt','Walt','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    director.inject_tip(conn, tip_id)

    walt = (memory.read_state(conn).get("callers") or {}).get("Walt") or {}
    assert walt.get("shoutout_owed") is True


def test_song_request_intake_remembers_caller(conn, full_shows):
    from app.services import director, memory

    conn.execute(
        "INSERT INTO song_requests (description, caller_name, status) "
        "VALUES ('something slow for the fog','Pearl','pending')"
    )
    req_id = int(conn.execute("SELECT id FROM song_requests").fetchone()["id"])
    director.inject_song_request(conn, req_id)

    pearl = (memory.read_state(conn).get("callers") or {}).get("Pearl") or {}
    assert pearl["mention_count"] == 1
    assert pearl["topic"] == "something slow for the fog"


def test_hotline_client_tool_shoutout_sets_debt(client):
    """End-to-end intake via the hotline client-tool sets the owed shoutout."""
    res = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_shoutout",
            "conversation_id": "conv-xyz",
            "payload": {"caller_name": "Esther", "shoutout": "thinking of you tonight"},
        },
    )
    assert res.status_code == 200
    mem = client.get("/api/memory").json()
    esther = (mem["state"].get("callers") or {}).get("Esther") or {}
    assert esther.get("shoutout_owed") is True
    # exactly one mention bump (no double-count across the two upsert paths).
    assert esther.get("mention_count") == 1


# ===========================================================================
# 2) Post-air recap + caller bookkeeping (heuristic, no LLM)
# ===========================================================================


def test_talk_air_writes_thread_advances_caller_and_clears_shoutout(conn, full_shows):
    from app.services import memory, playout

    # Ruth is owed a shoutout and was heard once before.
    memory.write_state(
        conn,
        {"callers": {"Ruth": {"shoutout_owed": True, "topic": "the lake", "mention_count": 1}}},
    )
    # A talk slot bound to Ruth's tip (the Director fed it into this segment).
    conn.execute(
        "INSERT INTO tips (topic, text, caller_name, status) "
        "VALUES ('the lake','past the lake','Ruth','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status, intent, script) "
        "VALUES (7.0, ?, 'ready', ?, ?)",
        (
            _talk_show_id(conn),
            json.dumps({"wheel_role": "TALK", "callbacks": ["Ruth"]}),
            json.dumps({"segment_title": "out past the lake", "timeline": []}),
        ),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])
    conn.execute("INSERT INTO slot_tips (slot_id, tip_id) VALUES (?,?)", (slot_id, tip_id))

    before = conn.execute(
        "SELECT COUNT(*) AS c FROM station_memory_events"
    ).fetchone()["c"]

    playout.advance(conn, slot_id)

    # An 'aired' event with the heuristic recap (the segment_title).
    ev = conn.execute(
        "SELECT kind, slot_id, summary FROM station_memory_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    after = conn.execute(
        "SELECT COUNT(*) AS c FROM station_memory_events"
    ).fetchone()["c"]
    assert after == before + 1
    assert ev["kind"] == "aired"
    assert ev["slot_id"] == slot_id
    assert "out past the lake" in ev["summary"]

    state = memory.read_state(conn)
    # recent_threads gained a {summary, slot_index} entry keyed by slot distance.
    threads = state["recent_threads"]
    assert threads[-1]["slot_index"] == 7.0
    assert "out past the lake" in threads[-1]["summary"]

    ruth = state["callers"]["Ruth"]
    assert ruth["shoutout_owed"] is False            # debt paid on air
    assert ruth["last_heard_slot"] == 7.0            # advanced by slot distance
    assert ruth["mention_count"] == 2                # bumped (heard again)


def test_music_recap_names_track_and_dedication(conn, full_shows):
    """A music slot's heuristic recap is the track title + dedication — no LLM."""
    from app.services import memory, playout

    music_show = int(
        conn.execute("SELECT id FROM shows WHERE type='music_block'").fetchone()["id"]
    )
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status, intent, script, composition_log) "
        "VALUES (3.0, ?, 'ready', ?, ?, ?)",
        (
            music_show,
            json.dumps({"wheel_role": "MUSIC", "shoutout": "Pearl"}),
            json.dumps({"segment_title": "Roadhouse intro", "timeline": []}),
            json.dumps({"mode": "music_block", "track_title": "Black Lake Waltz",
                        "dedication": "Pearl"}),
        ),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])
    playout.advance(conn, slot_id)

    ev = conn.execute(
        "SELECT summary FROM station_memory_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert "Black Lake Waltz" in ev["summary"]
    assert "Pearl" in ev["summary"]


# ===========================================================================
# 3) Seeded running bit: due after recurrence_target slots, resets after air
# ===========================================================================


def test_seeded_bit_due_after_recurrence_then_resets_after_air(conn, full_shows, monkeypatch):
    from app.config import settings
    from app.services import director, memory

    # Seed a single canonical bit used 10 slots ago, recurring every 18 slots.
    memory.write_state(
        conn,
        {
            "running_bits": [
                {
                    "id": "brown_shoe",
                    "description": "the single brown shoe found by the lake (it hums)",
                    "last_used_slot": 10,
                    "recurrence_target": 18,
                }
            ]
        },
    )

    # Not yet due: only a few slots have passed since it was used.
    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 6)
    director.plan(conn)
    talk_now = conn.execute(
        "SELECT s.intent AS intent FROM schedule_slots s JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='talk' ORDER BY s.seq LIMIT 1"
    ).fetchone()
    if talk_now:
        assert "recurring_bit" not in json.loads(talk_now["intent"])

    # Plan well past the recurrence_target → slot_index - 10 >= 18 ⇒ the bit is due
    # and surfaces into a talk slot's intent.
    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 40)
    director.plan(conn)
    due_talk = conn.execute(
        "SELECT s.id AS id, s.intent AS intent FROM schedule_slots s "
        "JOIN shows sh ON sh.id=s.show_id "
        "WHERE sh.type='talk' AND s.intent LIKE '%recurring_bit%' ORDER BY s.seq LIMIT 1"
    ).fetchone()
    assert due_talk is not None, "the seeded bit should become due and surface"
    intent = json.loads(due_talk["intent"])
    assert intent["recurring_bit"]["id"] == "brown_shoe"

    # Air that slot → the bit's last_used_slot resets to this slot (felt cadence).
    seq = conn.execute(
        "SELECT seq FROM schedule_slots WHERE id=?", (due_talk["id"],)
    ).fetchone()["seq"]
    conn.execute(
        "UPDATE schedule_slots SET status='ready' WHERE id=?", (due_talk["id"],)
    )
    from app.services import playout

    playout.advance(conn, due_talk["id"])
    bit = next(
        b for b in memory.read_state(conn)["running_bits"] if b["id"] == "brown_shoe"
    )
    assert bit["last_used_slot"] == seq


def test_seed_demo_seeds_running_bits_idempotently(conn):
    """scripts.seed_demo seeds the canonical Glassfall bits, no dupes on re-seed."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    from scripts.seed_demo import seed
    from app.services import memory

    s1 = seed(conn)
    s2 = seed(conn)  # re-seed must not duplicate
    assert s1["running_bits_added"] == 4
    assert s2["running_bits_added"] == 0

    bits = memory.read_state(conn)["running_bits"]
    ids = [b["id"] for b in bits]
    assert ids == ["brown_shoe", "clocks_253", "sawmill_lullaby", "courthouse_owls"]
    # every canonical bit carries a slot-count recurrence cadence.
    assert all(isinstance(b["recurrence_target"], int) for b in bits)


# ===========================================================================
# 4) build_digest is compact + prompt-shaped (docs/03 §7)
# ===========================================================================


def test_build_digest_includes_callers_threads_bit_and_pending(conn):
    from app.services import memory

    memory.write_state(
        conn,
        {
            "callers": {
                "Ruth": {"shoutout_owed": True, "topic": "the lake", "mention_count": 3},
                "Walt": {"topic": "the clocks", "mention_count": 1},
            },
            "running_bits": [
                {"id": "brown_shoe", "description": "the brown shoe that hums",
                 "last_used_slot": 12, "recurrence_target": 18},
            ],
            "recent_threads": [
                {"summary": "the lullaby came back", "slot_index": 4},
                {"summary": "out past the lake", "slot_index": 6},
            ],
            "pending": {"tips": [1, 2], "requests": [3]},
        },
    )

    digest = memory.build_digest(conn)
    # recent threads (earlier tonight)
    assert "out past the lake" in digest
    # known callers + owed shoutout debt named
    assert "Ruth" in digest and "Walt" in digest
    assert "Owed shoutouts" in digest and "Ruth" in digest
    # the active running bit
    assert "brown shoe that hums" in digest
    # pending promises
    assert "promised tip" in digest and "promised request" in digest


# ===========================================================================
# 5) PUT /memory deep-merges without clobbering siblings
# ===========================================================================


def test_merge_state_does_not_clobber_siblings(conn):
    from app.services import memory

    memory.write_state(
        conn,
        {
            "callers": {
                "Ruth": {"mention_count": 2, "topic": "the lake"},
                "Walt": {"mention_count": 1},
            },
            "running_bits": [{"id": "brown_shoe", "description": "the shoe"}],
        },
    )

    # A partial PUT touching only one caller's field must keep Walt + running_bits.
    memory.merge_state(conn, {"callers": {"Ruth": {"shoutout_owed": True}}})

    state = memory.read_state(conn)
    assert state["callers"]["Ruth"]["shoutout_owed"] is True
    assert state["callers"]["Ruth"]["mention_count"] == 2   # not clobbered
    assert state["callers"]["Ruth"]["topic"] == "the lake"  # not clobbered
    assert state["callers"]["Walt"]["mention_count"] == 1   # sibling intact
    assert state["running_bits"][0]["id"] == "brown_shoe"   # sibling key intact


def test_put_memory_endpoint_merges_without_clobbering(client):
    client.put(
        "/api/memory",
        json={"state": {"callers": {"Ruth": {"mention_count": 2, "topic": "the lake"}}}},
    )
    # second partial PUT adds a new caller without dropping Ruth.
    client.put("/api/memory", json={"state": {"callers": {"Walt": {"mention_count": 1}}}})

    state = client.get("/api/memory").json()["state"]
    assert state["callers"]["Ruth"]["mention_count"] == 2
    assert state["callers"]["Ruth"]["topic"] == "the lake"
    assert state["callers"]["Walt"]["mention_count"] == 1
