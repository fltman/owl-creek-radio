"""API smoke tests: health, station-context, shows CRUD, slots gap-insert,
player next/fallback."""

from __future__ import annotations


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["db"] is True
    assert set(body) == {"ok", "db", "renderer", "ffmpeg"}


def test_station_context_get_and_put(client):
    r = client.get("/api/station-context")
    assert r.status_code == 200
    assert r.json()["id"] == 1
    assert r.json()["name"] == "Owl Creek Radio"  # schema default

    r2 = client.put(
        "/api/station-context",
        json={"slogan": "after the lights go out", "city": "Glassfall"},
    )
    assert r2.status_code == 200
    assert r2.json()["slogan"] == "after the lights go out"
    assert r2.json()["city"] == "Glassfall"
    # writer_model default preserved
    assert r2.json()["writer_model"] == "google/gemini-3.5-flash"


def test_shows_crud(client):
    payload = {
        "name": "After the Lights Go Out",
        "type": "talk",
        "voices": ["EXAVITQu4vr4xnSDxMaL"],
        "prompt": "You host the late-night talk hour.",
        "data_sources": ["hotline_tips", "song_requests"],
        "cadence": "anchor",
        "duration_sec": 240,
    }
    r = client.post("/api/shows", json=payload)
    assert r.status_code == 201
    show = r.json()
    sid = show["id"]
    assert show["voices"] == ["EXAVITQu4vr4xnSDxMaL"]
    assert show["data_sources"] == ["hotline_tips", "song_requests"]
    assert show["enabled"] is True

    r = client.get(f"/api/shows/{sid}")
    assert r.status_code == 200
    assert r.json()["name"] == "After the Lights Go Out"

    r = client.put(f"/api/shows/{sid}", json={"duration_sec": 200, "enabled": False})
    assert r.status_code == 200
    assert r.json()["duration_sec"] == 200
    assert r.json()["enabled"] is False

    r = client.get("/api/shows?enabled=false")
    assert any(s["id"] == sid for s in r.json())
    r = client.get("/api/shows?enabled=true")
    assert all(s["id"] != sid for s in r.json())

    r = client.delete(f"/api/shows/{sid}?hard=true")
    assert r.status_code == 204
    r = client.get(f"/api/shows/{sid}")
    assert r.status_code == 404


def _make_show(client, name="The Roadhouse Hour", type_="music_block"):
    r = client.post(
        "/api/shows",
        json={"name": name, "type": type_, "voices": ["v1"], "prompt": "p"},
    )
    assert r.status_code == 201
    return r.json()["id"]


def test_slots_seq_gap_insert(client):
    show_id = _make_show(client)

    # Two appended slots get integer-ish seqs.
    a = client.post("/api/slots", json={"show_id": show_id}).json()
    b = client.post("/api/slots", json={"show_id": show_id}).json()
    assert b["seq"] > a["seq"]

    # Insert between a and b → midpoint seq.
    mid = client.post(
        "/api/slots", json={"show_id": show_id, "after_seq": a["seq"]}
    ).json()
    assert a["seq"] < mid["seq"] < b["seq"]

    # Ordering by seq is a, mid, b.
    listing = client.get("/api/slots").json()
    seqs = [s["seq"] for s in listing]
    assert seqs == sorted(seqs)
    ids_in_order = [s["id"] for s in listing]
    assert ids_in_order.index(a["id"]) < ids_in_order.index(mid["id"]) < ids_in_order.index(b["id"])


def test_slot_delete_and_requeue(client):
    show_id = _make_show(client)
    s = client.post("/api/slots", json={"show_id": show_id}).json()
    # planned → deletable
    r = client.delete(f"/api/slots/{s['id']}")
    assert r.status_code == 204
    r = client.get(f"/api/slots/{s['id']}")
    assert r.status_code == 404


def test_player_next_fallback_when_nothing_ready(client):
    # No ready slots → fallback bed (id:-1), without consuming a slot or advancing seq.
    r = client.get("/api/player/next")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == -1
    assert body["is_fallback"] is True


def test_now_playing_204_when_idle(client):
    r = client.get("/api/player/now-playing")
    assert r.status_code == 204


def test_director_plan_populates_queue(client):
    # Need at least one enabled show for the Director to plan.
    _make_show(client, name="Music", type_="music_block")
    r = client.post("/api/director/plan", json={"count": 3})
    assert r.status_code == 200
    body = r.json()
    assert body["appended"] == 3
    assert body["planned_total"] >= 3
    # clock-wheel exposes the wheel + tail
    cw = client.get("/api/director/clock-wheel").json()
    assert len(cw["wheel"]) == 12
    assert len(cw["tail"]) >= 3
