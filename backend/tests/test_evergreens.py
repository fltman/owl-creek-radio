"""Phase-2.5 evergreen-filler tests — the 3-rung gap ladder, offline.

No network: the gap-ladder tests use direct ``evergreens`` inserts, and the
generator test uses the dry-run placeholder (real ffmpeg, zero API spend).

Covered:
  * with ready evergreens + an empty buffer, ``/player/next`` returns
    ``fallback_kind:"evergreen"`` (NOT the bed), does NOT consume a real slot,
    and ROTATES least-recently-played (play_count increments, last_played_at
    advances, repeated calls cycle the pool);
  * with NO ready evergreens, ``/player/next`` returns ``fallback_kind:"bed"``;
  * the evergreen rung is preferred over the bed but yields to a ready real slot;
  * the read API (list + one) reflects status/play_count/last_played_at;
  * ``scripts/make_evergreens.py --dry-run`` builds ready rows with playable audio
    via the same status transitions, idempotent by topic + honoring --force;
  * ``init_db`` idempotently provides the evergreens table on an existing DB.
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _insert_evergreen(
    conn,
    *,
    topic,
    title=None,
    script="a word from town",
    audio_rel=None,
    duration=12,
    status="ready",
    last_played_at=None,
    play_count=0,
):
    """Insert a ready evergreen and synthesize a tiny on-disk asset for it.

    The gap picker requires the audio file to actually exist (it skips/marks
    failed any evergreen whose file vanished), so we write a stub mp3.
    """
    from app.config import settings

    cur = conn.execute(
        "INSERT INTO evergreens (topic, title, script, voice_id, audio_path, "
        "duration_sec, status, play_count, last_played_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (
            topic,
            title or topic,
            script,
            "v1",
            None,  # set below once we know the id
            duration,
            status,
            play_count,
            last_played_at,
        ),
    )
    eid = int(cur.lastrowid)
    rel = audio_rel or f"evergreens/{eid}.mp3"
    out = settings.media_dir / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"ID3mock-evergreen")
    conn.execute("UPDATE evergreens SET audio_path=? WHERE id=?", (rel, eid))
    return eid


@pytest.fixture()
def talk_show(conn):
    conn.execute(
        "INSERT INTO shows (name, type, voices, prompt, duration_sec) "
        "VALUES ('After the Lights Go Out','talk', ?, 'p', 30)",
        (json.dumps(["v1"]),),
    )
    return int(conn.execute("SELECT id FROM shows WHERE type='talk'").fetchone()["id"])


# ---------------------------------------------------------------------------
# init_db idempotency (existing-DB migration)
# ---------------------------------------------------------------------------


def test_evergreens_table_present_and_idempotent(temp_db):
    """ensure_migrations creates the table; re-running init_db is a no-op."""
    from app.db import connect
    from app.init_db import init_db

    c = connect(temp_db)
    try:
        row = c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='evergreens'"
        ).fetchone()
        assert row is not None
        idx = c.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND name='idx_evergreens_rotation'"
        ).fetchone()
        assert idx is not None
    finally:
        c.close()

    # Re-applying must not raise (IF NOT EXISTS) and must not duplicate rows.
    assert init_db(temp_db) is False  # base schema already present
    init_db(temp_db)  # second call still fine


# ---------------------------------------------------------------------------
# Gap ladder — evergreen preferred over bed
# ---------------------------------------------------------------------------


def test_player_next_returns_evergreen_not_bed_when_pool_ready(conn):
    from app.services import playout

    eid = _insert_evergreen(conn, topic="library_buffet", title="The Quiet Room")

    res = playout.advance(conn, None)
    assert res["is_fallback"] is True
    assert res["fallback_kind"] == "evergreen"
    assert res["evergreen_id"] == eid
    assert res["audio_url"] is not None
    assert res["title"] == "The Quiet Room"
    assert isinstance(res.get("script_excerpt"), str)
    # Stable negative payload id, distinct from the bed (-1).
    assert res["slot_id"] < -1


def test_player_next_falls_back_to_bed_when_no_evergreens(conn):
    from app.services import playout

    res = playout.advance(conn, None)
    assert res["is_fallback"] is True
    assert res["fallback_kind"] == "bed"
    assert res["slot_id"] == -1


def test_failed_or_generating_evergreens_are_ignored(conn):
    from app.services import playout

    _insert_evergreen(conn, topic="t_fail", status="failed")
    _insert_evergreen(conn, topic="t_gen", status="generating")

    # Neither is 'ready' → still the bed.
    res = playout.advance(conn, None)
    assert res["fallback_kind"] == "bed"


def test_ready_real_slot_beats_evergreen(conn, talk_show):
    """Rung 1 (ready slot) wins over rung 2 (evergreen)."""
    from app.config import settings
    from app.services import playout

    _insert_evergreen(conn, topic="library_buffet")
    # A ready real slot with on-disk audio.
    out = settings.media_dir / "slots" / "1.mp3"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b"ID3slot")
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status, audio_path, duration_sec) "
        "VALUES (1.0, ?, 'ready', 'slots/1.mp3', 30)",
        (talk_show,),
    )

    res = playout.advance(conn, None)
    assert res["is_fallback"] is False
    assert res.get("fallback_kind") is None
    assert res["audio_url"] == "/media/slots/1.mp3"


# ---------------------------------------------------------------------------
# Rotation — least-recently-played, no slot consumed
# ---------------------------------------------------------------------------


def test_evergreen_fallback_does_not_consume_a_slot(conn):
    from app.services import playout

    _insert_evergreen(conn, topic="t1")

    playout.advance(conn, None)
    state = playout.get_playout_state(conn)
    assert state["is_fallback"] == 1
    assert state["current_seq"] is None
    # No phantom schedule_slots row was created.
    total = conn.execute("SELECT COUNT(*) AS c FROM schedule_slots").fetchone()["c"]
    assert total == 0


def test_evergreen_rotation_increments_and_advances(conn):
    """Each gap-bridge bumps play_count + last_played_at on the chosen evergreen."""
    from app.services import playout

    eid = _insert_evergreen(conn, topic="t1")

    playout.advance(conn, None)
    row = conn.execute(
        "SELECT play_count, last_played_at FROM evergreens WHERE id=?", (eid,)
    ).fetchone()
    assert row["play_count"] == 1
    assert row["last_played_at"] is not None
    first_ts = row["last_played_at"]

    # Second bridge bumps it again (only one in the pool → same one).
    playout.advance(conn, None)
    row2 = conn.execute(
        "SELECT play_count, last_played_at FROM evergreens WHERE id=?", (eid,)
    ).fetchone()
    assert row2["play_count"] == 2
    assert row2["last_played_at"] >= first_ts


def test_evergreen_rotation_cycles_least_recently_played(conn):
    """A pool of three cycles A→B→C before returning to A (round-robin by LRP)."""
    from app.services import playout

    a = _insert_evergreen(conn, topic="a")
    b = _insert_evergreen(conn, topic="b")
    c = _insert_evergreen(conn, topic="c")
    by_payload = {}

    picks = []
    for _ in range(6):
        res = playout.advance(conn, None)
        assert res["fallback_kind"] == "evergreen"
        by_payload.setdefault(res["evergreen_id"], 0)
        by_payload[res["evergreen_id"]] += 1
        picks.append(res["evergreen_id"])

    # All three appear; the first three picks are the three distinct evergreens
    # (never-played first), and over six picks each plays exactly twice.
    assert set(picks) == {a, b, c}
    assert set(picks[:3]) == {a, b, c}
    assert by_payload == {a: 2, b: 2, c: 2}

    # And the sixth pick is the least-recently-played again, not a repeat-in-a-row.
    assert picks[3] != picks[2]


def test_evergreen_pick_skips_missing_audio_file(conn):
    """If a row's audio vanished, the picker marks it failed and uses the next."""
    from app.config import settings
    from app.services import playout

    # First (lowest id, never played) points at a file we delete.
    gone = _insert_evergreen(conn, topic="gone")
    (settings.media_dir / f"evergreens/{gone}.mp3").unlink()
    good = _insert_evergreen(conn, topic="good")

    res = playout.advance(conn, None)
    assert res["evergreen_id"] == good
    # The broken one was demoted out of the rotation.
    status = conn.execute(
        "SELECT status FROM evergreens WHERE id=?", (gone,)
    ).fetchone()["status"]
    assert status == "failed"


# ---------------------------------------------------------------------------
# Player API surface (TestClient)
# ---------------------------------------------------------------------------


def test_player_next_endpoint_exposes_fallback_kind(client, temp_db):
    from app.db import connect

    c = connect(temp_db)
    try:
        _insert_evergreen(c, topic="pie_of_the_week", title="Pie of the Week")
    finally:
        c.close()

    r = client.get("/api/player/next")
    assert r.status_code == 200
    body = r.json()
    assert body["is_fallback"] is True
    assert body["fallback_kind"] == "evergreen"
    assert body["evergreen_id"] is not None
    assert body["script_excerpt"]


def test_player_next_endpoint_bed_when_empty(client):
    r = client.get("/api/player/next")
    assert r.status_code == 200
    body = r.json()
    assert body["is_fallback"] is True
    assert body["fallback_kind"] == "bed"
    assert body["slot_id"] == -1


def test_evergreens_list_and_get_endpoints(client, temp_db):
    from app.db import connect

    c = connect(temp_db)
    try:
        eid = _insert_evergreen(
            c, topic="courthouse_owl_count", title="Nine Nights", play_count=3
        )
    finally:
        c.close()

    r = client.get("/api/evergreens")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    assert rows[0]["topic"] == "courthouse_owl_count"
    assert rows[0]["play_count"] == 3
    assert rows[0]["audio_url"] is not None

    r2 = client.get("/api/evergreens?status=ready")
    assert len(r2.json()) == 1
    r3 = client.get("/api/evergreens?status=failed")
    assert r3.json() == []

    r4 = client.get(f"/api/evergreens/{eid}")
    assert r4.status_code == 200
    assert r4.json()["id"] == eid

    assert client.get("/api/evergreens/999999").status_code == 404


# ---------------------------------------------------------------------------
# Generator (dry-run, real ffmpeg, no network)
# ---------------------------------------------------------------------------


def test_make_evergreens_dry_run_builds_ready_pool(conn):
    import importlib

    mk = importlib.import_module("scripts.make_evergreens")

    results = mk.ensure_pool(conn, dry_run=True, count=3)
    assert len(results) == 3
    assert all(r["action"] == "created" for r in results), results

    rows = conn.execute(
        "SELECT topic, status, script, audio_path, duration_sec FROM evergreens "
        "ORDER BY id"
    ).fetchall()
    assert len(rows) == 3
    for row in rows:
        assert row["status"] == "ready"
        assert row["script"].startswith("[dry-run evergreen]")
        assert row["audio_path"].startswith("evergreens/")
        assert (row["duration_sec"] or 0) > 0
        from app.config import settings

        assert (settings.media_dir / row["audio_path"]).exists()


def test_make_evergreens_idempotent_by_topic_and_force(conn):
    import importlib

    mk = importlib.import_module("scripts.make_evergreens")

    first = mk.ensure_pool(conn, dry_run=True, count=2)
    assert all(r["action"] == "created" for r in first)

    # Re-run without force → both skipped, no duplicate rows.
    again = mk.ensure_pool(conn, dry_run=True, count=2)
    assert all(r["action"] == "skipped" for r in again)
    count = conn.execute("SELECT COUNT(*) AS c FROM evergreens").fetchone()["c"]
    assert count == 2

    # Force → rebuilt (action 'forced'), still no duplicates, stats reset.
    forced = mk.ensure_pool(conn, dry_run=True, count=2, force=True)
    assert all(r["action"] == "forced" for r in forced)
    count2 = conn.execute("SELECT COUNT(*) AS c FROM evergreens").fetchone()["c"]
    assert count2 == 2


def test_make_evergreens_dry_run_then_player_uses_it(conn):
    """End-to-end: build one evergreen dry-run, then the gap path serves it."""
    import importlib

    mk = importlib.import_module("scripts.make_evergreens")
    from app.services import playout

    mk.ensure_pool(conn, dry_run=True, count=1)

    res = playout.advance(conn, None)
    assert res["fallback_kind"] == "evergreen"
    assert res["audio_url"] is not None
