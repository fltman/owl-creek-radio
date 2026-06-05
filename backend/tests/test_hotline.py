"""Hotline pipeline tests (phase 5) — NO network, NO live agent.

The whole ElevenAgents call path is exercised with MOCKED payloads + forged
signatures (``elevenlabs_convai.sign_payload`` signs exactly the way ElevenLabs
would), so these run offline at zero spend. Covered:

  * CLIENT-TOOL writes a PROVISIONAL tip / song-request keyed on
    ``conversation_id`` and injects it immediately (on-air queue updates);
  * the WEBHOOK with a VALID signature RECONCILES a provisional row into a final
    typed record in place (``provisional`` cleared) — never a duplicate;
  * a WEBHOOK-FIRST call (no client tool) CREATES + injects the typed record;
  * an INVALID signature → 401, and a missing-secret → 501;
  * the client-tool + webhook never double-inject the same logical tip (dedup on
    ``conversation_id``);
  * the PULL fallback returns 503 when ``ELEVENLABS_API_KEY`` is unset.
"""

from __future__ import annotations

import json

import pytest


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _seed_shows(client):
    """The six Owl Creek shows (with hotline_tips/song_requests sources) so the
    Director has PLANNED talk + music slots for injection to land in."""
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
            json={
                "name": name,
                "type": typ,
                "voices": ["v1"],
                "prompt": "p",
                "data_sources": ds,
                "cadence": cad,
            },
        )
        assert r.status_code == 201
    # Plan a horizon so there are open talk + music slots to inject into.
    client.post("/api/director/plan", json={"count": 24})


@pytest.fixture()
def webhook_secret(monkeypatch):
    """Configure a webhook secret so the webhook path is enabled (not 501)."""
    from app.config import settings

    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "wsec_test_secret")
    return "wsec_test_secret"


def _signed(body: dict):
    """Serialize ``body`` and forge a valid ``elevenlabs-signature`` for it."""
    from app.services import elevenlabs_convai

    raw = json.dumps(body).encode()
    sig = elevenlabs_convai.sign_payload(raw)
    return raw, sig


def _tip_rows(conn, conv_id):
    return conn.execute(
        "SELECT * FROM tips WHERE conversation_id=? ORDER BY id", (conv_id,)
    ).fetchall()


def _songreq_rows(conn, conv_id):
    return conn.execute(
        "SELECT * FROM song_requests WHERE conversation_id=? ORDER BY id", (conv_id,)
    ).fetchall()


# ---------------------------------------------------------------------------
# 1) CLIENT-TOOL — provisional row + immediate injection
# ---------------------------------------------------------------------------


def test_client_tool_tip_creates_provisional_and_injects(client, conn):
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_tip",
            "conversation_id": "conv_tip_1",
            "payload": {"tip_topic": "the lake", "tip_summary": "lights under the water"},
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["tip_id"]
    assert data["spoken_confirmation"]  # agent reads this back

    rows = _tip_rows(conn, "conv_tip_1")
    assert len(rows) == 1
    assert rows[0]["provisional"] == 1
    assert rows[0]["text"] == "lights under the water"

    # Injected: the tip landed in some PLANNED talk slot's intent.
    cw = client.get("/api/director/clock-wheel").json()
    found = any(
        data["tip_id"] in (json.loads(s["intent"]) if isinstance(s.get("intent"), str) else (s.get("intent") or {})).get("tip_ids", [])
        for s in cw["tail"]
    )
    assert found


def test_client_tool_song_request_creates_provisional(client, conn):
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_song_request",
            "conversation_id": "conv_song_1",
            "payload": {
                "song_request": "Wicked Game",
                "artist": "Chris Isaak",
                "caller_name": "Earl",
            },
        },
    )
    assert r.status_code == 200
    assert r.json()["song_request_id"]

    rows = _songreq_rows(conn, "conv_song_1")
    assert len(rows) == 1
    assert rows[0]["provisional"] == 1
    assert rows[0]["artist"] == "Chris Isaak"


def test_client_tool_tolerates_missing_fields(client, conn):
    """Empty payload must not 500 — the agent may invoke the tool sparsely."""
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={"action": "add_tip", "conversation_id": "conv_sparse", "payload": {}},
    )
    assert r.status_code == 200
    rows = _tip_rows(conn, "conv_sparse")
    assert len(rows) == 1
    assert rows[0]["text"]  # a placeholder text, not NULL


def test_client_tool_shoutout_is_stored_as_tip(client, conn):
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_shoutout",
            "conversation_id": "conv_shout",
            "payload": {"caller_name": "Mabel", "text": "hi to the night shift"},
        },
    )
    assert r.status_code == 200
    rows = _tip_rows(conn, "conv_shout")
    assert len(rows) == 1
    assert rows[0]["caller_name"] == "Mabel"
    assert rows[0]["provisional"] == 1


def test_client_tool_song_request_reads_back_title_and_caller(client):
    """The spoken confirmation repeats the caller's OWN song + name (the strongest
    'I was heard' beat) — not a generic receipt."""
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_song_request",
            "conversation_id": "conv_song_readback",
            "payload": {"title": "Black Lake Waltz", "caller_name": "Ruth"},
        },
    )
    assert r.status_code == 200
    conf = r.json()["spoken_confirmation"]
    assert "Black Lake Waltz" in conf
    assert "Ruth" in conf


def test_client_tool_shoutout_reads_back_caller_name(client):
    """A shoutout confirmation names the caller back when we have a name."""
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_shoutout",
            "conversation_id": "conv_shout_readback",
            "payload": {"caller_name": "Mabel"},
        },
    )
    assert r.status_code == 200
    assert "Mabel" in r.json()["spoken_confirmation"]


def test_client_tool_song_request_readback_falls_back_without_fields(client):
    """No title/name → still a warm, in-world confirmation (no broken interpolation)."""
    _seed_shows(client)
    r = client.post(
        "/api/hotline/client-tool",
        json={"action": "add_song_request", "conversation_id": "conv_song_bare", "payload": {}},
    )
    assert r.status_code == 200
    conf = r.json()["spoken_confirmation"]
    assert conf and "past the lake" in conf


# ---------------------------------------------------------------------------
# 2) WEBHOOK — reconcile provisional → final (merge, no duplicate)
# ---------------------------------------------------------------------------


def _webhook_body(conv_id, results):
    return {
        "type": "post_call_transcription",
        "event_timestamp": 1_700_000_000,
        "data": {
            "conversation_id": conv_id,
            "analysis": {"data_collection_results": results},
        },
    }


def test_webhook_reconciles_provisional_tip_in_place(client, conn, webhook_secret):
    _seed_shows(client)
    # Mid-call client tool first (provisional row).
    client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_tip",
            "conversation_id": "conv_merge_tip",
            "payload": {"tip_summary": "mid-call rough text"},
        },
    )
    before = _tip_rows(conn, "conv_merge_tip")
    assert len(before) == 1 and before[0]["provisional"] == 1

    # Post-call webhook reconciles into the SAME row.
    body = _webhook_body(
        "conv_merge_tip",
        {
            "tip_topic": {"value": "the bridge"},
            "tip_summary": {"value": "saw a light on the old bridge"},
            "caller_name": {"value": "Hank"},
        },
    )
    raw, sig = _signed(body)
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 200
    out = r.json()
    assert out["conversation_id"] == "conv_merge_tip"
    assert len(out["tips"]) == 1

    after = _tip_rows(conn, "conv_merge_tip")
    assert len(after) == 1  # MERGED, not duplicated
    assert after[0]["provisional"] == 0  # promoted to final
    assert after[0]["topic"] == "the bridge"
    assert after[0]["text"] == "saw a light on the old bridge"
    assert after[0]["caller_name"] == "Hank"


def test_webhook_reconciles_provisional_song_request_in_place(client, conn, webhook_secret):
    _seed_shows(client)
    client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_song_request",
            "conversation_id": "conv_merge_song",
            "payload": {"song_request": "rough title"},
        },
    )
    assert len(_songreq_rows(conn, "conv_merge_song")) == 1

    body = _webhook_body(
        "conv_merge_song",
        {
            "song_request": {"value": "In Dreams"},
            "artist": {"value": "Roy Orbison"},
            "is_explicit": {"value": False},
            "caller_name": {"value": "Dale"},
        },
    )
    raw, sig = _signed(body)
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 200
    assert len(r.json()["song_requests"]) == 1

    after = _songreq_rows(conn, "conv_merge_song")
    assert len(after) == 1  # merged
    assert after[0]["provisional"] == 0
    assert after[0]["description"] == "In Dreams"
    assert after[0]["artist"] == "Roy Orbison"


def test_webhook_first_creates_and_injects(client, conn, webhook_secret):
    """No client tool was used → webhook CREATES the typed record + injects it."""
    _seed_shows(client)
    assert len(_tip_rows(conn, "conv_webhook_first")) == 0

    body = _webhook_body(
        "conv_webhook_first",
        {
            "tip_topic": {"value": "the diner"},
            "tip_summary": {"value": "the pie is back on the menu"},
        },
    )
    raw, sig = _signed(body)
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 200
    tip_id = r.json()["tips"][0]

    rows = _tip_rows(conn, "conv_webhook_first")
    assert len(rows) == 1
    assert rows[0]["provisional"] == 0

    # Injected into a planned talk slot.
    cw = client.get("/api/director/clock-wheel").json()
    found = any(
        tip_id in (json.loads(s["intent"]) if isinstance(s.get("intent"), str) else (s.get("intent") or {})).get("tip_ids", [])
        for s in cw["tail"]
    )
    assert found


def test_client_tool_plus_webhook_no_double_inject(client, conn, webhook_secret):
    """Dedup on conversation_id: the tip is injected exactly ONCE across both paths."""
    _seed_shows(client)
    ct = client.post(
        "/api/hotline/client-tool",
        json={
            "action": "add_tip",
            "conversation_id": "conv_once",
            "payload": {"tip_summary": "a knock at the window"},
        },
    )
    tip_id = ct.json()["tip_id"]

    # Count how many planned slots reference this tip after the client tool.
    def _inject_count():
        return conn.execute(
            "SELECT COUNT(*) AS c FROM slot_tips WHERE tip_id=?", (tip_id,)
        ).fetchone()["c"]

    after_ct = _inject_count()
    assert after_ct == 1

    body = _webhook_body(
        "conv_once", {"tip_summary": {"value": "a knock at the window, refined"}}
    )
    raw, sig = _signed(body)
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 200

    # Still exactly one row and exactly one injection binding (no duplicate).
    assert len(_tip_rows(conn, "conv_once")) == 1
    assert _inject_count() == after_ct == 1


# ---------------------------------------------------------------------------
# Signature / configuration guards
# ---------------------------------------------------------------------------


def test_webhook_bad_signature_401(client, webhook_secret):
    body = _webhook_body("conv_bad", {"tip_summary": {"value": "nope"}})
    raw = json.dumps(body).encode()
    r = client.post(
        "/api/hotline/webhook",
        content=raw,
        headers={"elevenlabs-signature": "t=1700000000,v0=deadbeef"},
    )
    assert r.status_code == 401


def test_webhook_missing_signature_401(client, webhook_secret):
    body = _webhook_body("conv_nosig", {"tip_summary": {"value": "nope"}})
    raw = json.dumps(body).encode()
    r = client.post("/api/hotline/webhook", content=raw)
    assert r.status_code == 401


def test_webhook_wrong_secret_rejected_401(client, conn, monkeypatch):
    """A signature forged with a DIFFERENT secret must not verify."""
    from app.config import settings

    # Sign with secret A …
    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "secret_A")
    body = _webhook_body("conv_wrong", {"tip_summary": {"value": "x"}})
    raw, sig = _signed(body)
    # … but the server is configured with secret B.
    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "secret_B")
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 401


def test_webhook_501_when_secret_unset(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "")
    body = _webhook_body("conv_unset", {"tip_summary": {"value": "x"}})
    raw, sig = _signed(body)
    r = client.post(
        "/api/hotline/webhook", content=raw, headers={"elevenlabs-signature": sig}
    )
    assert r.status_code == 501


# ---------------------------------------------------------------------------
# 3) PULL FALLBACK — needs ELEVENLABS_API_KEY → 503 when unset
# ---------------------------------------------------------------------------


def test_pull_fallback_503_when_api_key_unset(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "ELEVENLABS_API_KEY", "")
    r = client.get("/api/hotline/conversations/conv_anything")
    assert r.status_code == 503


def test_pull_fallback_proxies_when_configured(client, conn, monkeypatch):
    """With a key set, the route proxies fetch_conversation + returns the typed
    data_collection_results (the network call itself is mocked)."""
    from app.config import settings
    from app.services import elevenlabs_convai

    monkeypatch.setattr(settings, "ELEVENLABS_API_KEY", "sk_test")

    async def _fake_fetch(conversation_id):
        return {
            "conversation_id": conversation_id,
            "analysis": {
                "data_collection_results": {
                    "song_request": {"value": "Sleepwalk"},
                    "artist": {"value": "Santo & Johnny"},
                }
            },
        }

    monkeypatch.setattr(elevenlabs_convai, "fetch_conversation", _fake_fetch)
    r = client.get("/api/hotline/conversations/conv_pull")
    assert r.status_code == 200
    body = r.json()
    assert body["conversation_id"] == "conv_pull"
    assert body["data_collection_results"]["song_request"] == "Sleepwalk"
    assert body["data_collection_results"]["artist"] == "Santo & Johnny"


# ---------------------------------------------------------------------------
# Unit: signature verify + data-collection parsing
# ---------------------------------------------------------------------------


def test_verify_signature_roundtrip(monkeypatch):
    from app.config import settings
    from app.services import elevenlabs_convai

    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "wsec_x")
    raw = b'{"hello":"world"}'
    sig = elevenlabs_convai.sign_payload(raw)
    assert elevenlabs_convai.verify_signature(raw, sig) is True
    # Tampered body fails.
    assert elevenlabs_convai.verify_signature(b'{"hello":"mars"}', sig) is False
    # Missing header fails.
    assert elevenlabs_convai.verify_signature(raw, None) is False


def test_verify_signature_rejects_stale_timestamp(monkeypatch):
    from app.config import settings
    from app.services import elevenlabs_convai

    monkeypatch.setattr(settings, "ELEVENLABS_WEBHOOK_SECRET", "wsec_x")
    raw = b'{"a":1}'
    # Forge a signature timestamped well outside the tolerance window.
    sig = elevenlabs_convai.sign_payload(raw, timestamp=1)
    assert elevenlabs_convai.verify_signature(raw, sig) is False


def test_parse_data_collection_drops_none_and_unwraps(monkeypatch):
    from app.services import elevenlabs_convai

    analysis = {
        "data_collection_results": {
            "song_request": {"value": "Crimson and Clover"},
            "artist": {"value": None},  # dropped (don't clobber on merge)
            "is_explicit": {"value": True},
            "tip_topic": "bare scalar",  # tolerated
        }
    }
    out = elevenlabs_convai.parse_data_collection(analysis)
    assert out == {
        "song_request": "Crimson and Clover",
        "is_explicit": True,
        "tip_topic": "bare scalar",
    }
