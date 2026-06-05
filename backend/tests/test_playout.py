"""Phase-2 playout hardening tests — the never-gap buffer loop, offline.

No network and (mostly) no ffmpeg: the render worker's ``render_slot_sync`` is
monkeypatched to a fast synchronous fake that flips a slot ``planned →
rendering → ready`` with a fixed duration, so we can assert the buffer-ahead and
Director plan-ahead behavior deterministically. One test exercises the REAL
``RENDER_DRY_RUN`` ffmpeg synthesis end to end to prove the dry-run mode lands a
playable file via the same status transitions.

Covered:
  * worker + Director fill ``planned`` to ``SCHEDULE_PLAN_AHEAD`` and READY audio
    reaches the buffer target;
  * ``/player/next`` drains in seq order, flipping statuses to ``aired``;
  * fallback bed returned when nothing is ready (is_fallback, no slot consumed);
  * post-air hook marks bound tips used + writes a ``station_memory_events`` row;
  * a failed render requeues under the cap, then is left ``failed`` past the cap;
  * ``RENDER_DRY_RUN`` produces a real ready slot with audio + duration.
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_shows(conn):
    """A minimal multi-type show set so the Director's wheel can resolve roles."""
    rows = [
        ("This Is KOWL", "station_id", 15),
        ("The Roadhouse Hour", "music_block", 30),
        ("After the Lights Go Out", "talk", 30),
        ("The Midnight Bulletin", "news", 20),
        ("Fog Report", "weather", 15),
        ("Damn Fine", "commercial", 15),
    ]
    for name, typ, dur in rows:
        conn.execute(
            "INSERT INTO shows (name, type, voices, prompt, data_sources, duration_sec) "
            "VALUES (?,?,?,?,?,?)",
            (name, typ, json.dumps(["v1"]), "p", json.dumps(["hotline_tips"]), dur),
        )
    return conn


def _fake_render(duration: float = 30.0):
    """Build a render_slot_sync stand-in: write a tiny mp3, mark slot ready."""

    def _do(conn, slot_id):
        from app.config import settings

        conn.execute(
            "UPDATE schedule_slots SET status='rendering', error=NULL WHERE id=?",
            (slot_id,),
        )
        out = settings.media_dir / "slots" / f"{slot_id}.mp3"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ID3mock-mp3")
        rel = str(out.relative_to(settings.media_dir))
        conn.execute(
            "UPDATE schedule_slots SET status='ready', audio_path=?, duration_sec=?, "
            "script=?, composition_log=?, "
            "rendered_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            (
                rel,
                int(duration),
                json.dumps({"segment_title": f"slot {slot_id}", "timeline": []}),
                json.dumps({"mode": "fake"}),
                slot_id,
            ),
        )
        row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
        return dict(row)

    return _do


# ---------------------------------------------------------------------------
# Director plan-ahead + spacing
# ---------------------------------------------------------------------------


def test_director_fills_planned_to_target(conn, seeded_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 12)
    director.plan(conn)  # top up to target
    planned = conn.execute(
        "SELECT COUNT(*) AS c FROM schedule_slots WHERE status='planned'"
    ).fetchone()["c"]
    assert planned == 12


def test_director_never_two_talk_back_to_back(conn, seeded_shows, monkeypatch):
    from app.config import settings
    from app.services import director

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 24)
    director.plan(conn)
    rows = conn.execute(
        "SELECT sh.type AS type FROM schedule_slots s "
        "JOIN shows sh ON sh.id=s.show_id ORDER BY s.seq"
    ).fetchall()
    types = [r["type"] for r in rows]
    # No two consecutive talk slots.
    assert not any(
        types[i] == "talk" and types[i + 1] == "talk" for i in range(len(types) - 1)
    ), types


def test_director_degrades_to_music_when_only_music_show(conn, monkeypatch):
    """With only a music show enabled, every furniture role degrades to music."""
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
    types = {
        r["type"]
        for r in conn.execute(
            "SELECT sh.type AS type FROM schedule_slots s "
            "JOIN shows sh ON sh.id=s.show_id"
        ).fetchall()
    }
    assert types == {"music_block"}


# ---------------------------------------------------------------------------
# Render worker buffer-ahead loop (renderer faked)
# ---------------------------------------------------------------------------


def test_worker_fills_buffer_to_target(temp_db, seeded_shows, monkeypatch):
    """The worker plans ahead + renders until ready-ahead seconds ≥ target."""
    from app.config import settings
    from app.services import render_worker, renderer

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 12)
    monkeypatch.setattr(settings, "RENDER_BUFFER_SECONDS", 120)
    monkeypatch.setattr(settings, "RENDER_CONCURRENCY", 1)
    monkeypatch.setattr(renderer, "render_slot_sync", _fake_render(duration=30.0))

    w = render_worker.RenderWorker()
    # Drive ticks synchronously until the buffer is full (or we give up).
    for _ in range(60):
        if not w._tick_once():
            break

    from app.db import connect

    c = connect(temp_db)
    try:
        ready_secs = c.execute(
            "SELECT COALESCE(SUM(duration_sec),0) AS s FROM schedule_slots WHERE status='ready'"
        ).fetchone()["s"]
        planned = c.execute(
            "SELECT COUNT(*) AS c FROM schedule_slots WHERE status='planned'"
        ).fetchone()["c"]
    finally:
        c.close()

    assert ready_secs >= 120  # buffer target met
    # Director keeps the tail populated even as the renderer drains it.
    assert planned >= 1


def test_worker_idles_when_buffer_full(temp_db, seeded_shows, monkeypatch):
    from app.config import settings
    from app.services import render_worker, renderer

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 4)
    monkeypatch.setattr(settings, "RENDER_BUFFER_SECONDS", 30)
    monkeypatch.setattr(renderer, "render_slot_sync", _fake_render(duration=30.0))

    w = render_worker.RenderWorker()
    for _ in range(20):
        if not w._tick_once():
            break
    # Once at/over target, a tick returns False (idle, no hot spin).
    assert w._tick_once() is False


def test_worker_failed_render_requeues_then_caps(temp_db, seeded_shows, monkeypatch):
    """A render that always fails is requeued under the cap, then left failed."""
    from app.config import settings
    from app.db import connect
    from app.services import render_worker, renderer

    monkeypatch.setattr(settings, "SCHEDULE_PLAN_AHEAD", 1)
    monkeypatch.setattr(settings, "RENDER_BUFFER_SECONDS", 600)
    # Make backoff zero so the test doesn't wait.
    monkeypatch.setattr(render_worker, "RETRY_BACKOFF_SECONDS", 0.0)

    def always_fail(conn, slot_id):
        conn.execute(
            "UPDATE schedule_slots SET status='failed', error='boom', "
            "render_attempts=render_attempts+1 WHERE id=?",
            (slot_id,),
        )
        raise RuntimeError("boom")

    monkeypatch.setattr(renderer, "render_slot_sync", always_fail)

    w = render_worker.RenderWorker()
    # Plan one slot, then tick until it's permanently failed.
    for _ in range(10):
        w._backoff_until = 0.0  # neutralize backoff window between ticks
        if not w._tick_once():
            break

    c = connect(temp_db)
    try:
        row = c.execute(
            "SELECT status, render_attempts FROM schedule_slots ORDER BY seq LIMIT 1"
        ).fetchone()
    finally:
        c.close()
    assert row["status"] == "failed"
    assert row["render_attempts"] >= render_worker.MAX_RENDER_ATTEMPTS


# ---------------------------------------------------------------------------
# Player drain + gap protection
# ---------------------------------------------------------------------------


def test_player_next_drains_in_seq_order_and_airs(conn, seeded_shows, monkeypatch):
    from app.services import playout, renderer

    monkeypatch.setattr(renderer, "render_slot_sync", _fake_render(duration=30.0))

    # Plan + render three slots.
    from app.services import director

    director.plan(conn, count=3)
    planned_ids = [
        int(r["id"])
        for r in conn.execute(
            "SELECT id FROM schedule_slots WHERE status='planned' ORDER BY seq"
        ).fetchall()
    ]
    for sid in planned_ids:
        renderer.render_slot_sync(conn, sid)

    # First /next (no finished slot) returns the lowest-seq ready slot.
    first = playout.advance(conn, None)
    assert first["slot_id"] == planned_ids[0]
    assert first["is_fallback"] is False

    # Finishing it airs it and returns the next ready in seq order.
    second = playout.advance(conn, first["slot_id"])
    assert second["slot_id"] == planned_ids[1]
    aired = conn.execute(
        "SELECT status FROM schedule_slots WHERE id=?", (first["slot_id"],)
    ).fetchone()["status"]
    assert aired == "aired"

    third = playout.advance(conn, second["slot_id"])
    assert third["slot_id"] == planned_ids[2]

    # Draining past the last ready slot → fallback, last slot aired.
    after = playout.advance(conn, third["slot_id"])
    assert after["is_fallback"] is True
    assert after["slot_id"] == -1


def test_player_next_fallback_does_not_consume_slot(conn, seeded_shows, monkeypatch):
    from app.services import director, playout, renderer

    monkeypatch.setattr(renderer, "render_slot_sync", _fake_render(duration=30.0))
    director.plan(conn, count=1)
    sid = int(
        conn.execute("SELECT id FROM schedule_slots ORDER BY seq LIMIT 1").fetchone()["id"]
    )
    renderer.render_slot_sync(conn, sid)

    # Air the only ready slot; next call has nothing ready → fallback.
    playout.advance(conn, None)  # current := sid
    res = playout.advance(conn, sid)  # airs sid, none ready → fallback
    assert res["is_fallback"] is True

    # The fallback did NOT advance the seq or create/consume a real slot.
    state = playout.get_playout_state(conn)
    assert state["is_fallback"] == 1
    assert state["current_seq"] is None
    # No phantom slot was inserted.
    total = conn.execute("SELECT COUNT(*) AS c FROM schedule_slots").fetchone()["c"]
    assert total == 1

    # A second fallback call is still a no-op drain (idempotent gap-bridge).
    res2 = playout.advance(conn, -1)
    assert res2["is_fallback"] is True
    total2 = conn.execute("SELECT COUNT(*) AS c FROM schedule_slots").fetchone()["c"]
    assert total2 == 1


def test_post_air_hook_marks_tip_used_and_writes_event(conn, seeded_shows):
    from app.services import playout

    # A talk slot with a bound pending tip, already ready.
    talk_id = int(
        conn.execute("SELECT id FROM shows WHERE type='talk'").fetchone()["id"]
    )
    conn.execute(
        "INSERT INTO tips (topic, text, status) VALUES ('lake','past the lake','pending')"
    )
    tip_id = int(conn.execute("SELECT id FROM tips").fetchone()["id"])
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status, script) VALUES (1.0, ?, 'ready', ?)",
        (talk_id, json.dumps({"segment_title": "the lake", "timeline": []})),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])
    conn.execute("INSERT INTO slot_tips (slot_id, tip_id) VALUES (?,?)", (slot_id, tip_id))

    before_events = conn.execute(
        "SELECT COUNT(*) AS c FROM station_memory_events"
    ).fetchone()["c"]

    playout.advance(conn, slot_id)

    tip_status = conn.execute(
        "SELECT status, used_in_slot_id FROM tips WHERE id=?", (tip_id,)
    ).fetchone()
    assert tip_status["status"] == "used"
    assert tip_status["used_in_slot_id"] == slot_id

    events = conn.execute(
        "SELECT kind, slot_id, summary FROM station_memory_events ORDER BY id DESC LIMIT 1"
    ).fetchone()
    after_events = conn.execute(
        "SELECT COUNT(*) AS c FROM station_memory_events"
    ).fetchone()["c"]
    assert after_events == before_events + 1
    assert events["kind"] == "aired"
    assert events["slot_id"] == slot_id


# ---------------------------------------------------------------------------
# RENDER_DRY_RUN end-to-end (real ffmpeg synthesis, no network)
# ---------------------------------------------------------------------------


def test_dry_run_render_produces_ready_slot(conn, seeded_shows, monkeypatch):
    from app.config import settings
    from app.services import renderer

    monkeypatch.setattr(settings, "RENDER_DRY_RUN", True)

    talk_id = int(conn.execute("SELECT id FROM shows WHERE type='talk'").fetchone()["id"])
    conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, status) VALUES (1.0, ?, 'planned')",
        (talk_id,),
    )
    slot_id = int(conn.execute("SELECT id FROM schedule_slots").fetchone()["id"])

    updated = renderer.render_slot_sync(conn, slot_id)

    assert updated["status"] == "ready"
    assert updated["audio_path"] == f"slots/{slot_id}.mp3"
    assert (updated["duration_sec"] or 0) > 0
    comp = json.loads(updated["composition_log"])
    assert comp["mode"] == "dry_run"
    script = json.loads(updated["script"])
    assert script["segment_title"].startswith("[dry-run]")
    assert (settings.media_dir / "slots" / f"{slot_id}.mp3").exists()


def test_render_status_reports_buffer_health(client, monkeypatch):
    """/render/status reflects ready-ahead counts/seconds + gap_risk accurately."""
    # Nothing ready yet → gap_risk true, zero ready-ahead.
    r = client.get("/api/render/status")
    assert r.status_code == 200
    body = r.json()
    assert body["buffer"]["ready_count"] == 0
    assert body["buffer"]["ready_seconds"] == 0
    assert body["gap_risk"] is True
