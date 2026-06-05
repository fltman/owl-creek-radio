"""Hotline intake (ElevenLabs Conversational AI) — phase 5.

An in-browser WebRTC call to an ElevenAgents agent yields a structured tip / song
request / shoutout. Three complementary paths (docs/02 §hotline, docs/05 §2),
merged on ``conversation_id`` so a single call never double-injects:

  * ``POST /hotline/client-tool`` — REAL-TIME client-tool sink (instant on-air UI).
    Writes a PROVISIONAL typed row keyed on ``conversation_id`` (``provisional=1``)
    and calls the Director injection (phase 3) immediately, then returns a
    ``spoken_confirmation`` the agent reads back ("Wait for response" enabled).
  * ``POST /hotline/webhook`` — DURABLE signed ``post_call_transcription`` webhook.
    Verifies the ``elevenlabs-signature`` HMAC + timestamp, then RECONCILES the
    provisional rows for that ``conversation_id`` into final typed records from
    ``analysis.data_collection_results`` (MERGE in place — provisional→0 — never a
    duplicate). If no provisional row exists (webhook-first / client-tool unused)
    it CREATES the typed record and injects it. 401 on bad signature.
  * ``GET /hotline/conversations/{id}`` — PULL fallback: proxy the EL
    GET-conversation endpoint (used when no public webhook URL is reachable).
    Needs ``ELEVENLABS_API_KEY`` → 503 if unconfigured.

  * ``POST /hotline/tips`` | ``POST /hotline/song-requests`` — manual/admin intake.
"""

from __future__ import annotations

import json
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..db import get_db
from ..enums import HotlineAction
from ..models import (
    HotlineClientTool,
    HotlineClientToolResponse,
    SongRequest,
    SongRequestCreate,
    Tip,
    TipCreate,
)
from ..services import director, elevenlabs_convai
from ..services import memory as mem

router = APIRouter()


# ===========================================================================
# 1) CLIENT-TOOL — real-time, writes a PROVISIONAL row + injects immediately.
# ===========================================================================


@router.post("/hotline/client-tool", response_model=HotlineClientToolResponse)
def client_tool(
    body: HotlineClientTool, conn: sqlite3.Connection = Depends(get_db)
) -> HotlineClientToolResponse:
    """Real-time client-tool sink.

    Tolerant of missing fields. Writes a PROVISIONAL row (``provisional=1``) keyed
    on ``conversation_id`` and fires the phase-3 Director injection so the on-air
    queue/UI updates instantly. Returns a ``spoken_confirmation`` for the agent to
    read back. The durable webhook later reconciles this same row in place.
    """
    p = body.payload or {}
    conv = body.conversation_id

    if body.action in (HotlineAction.add_tip, HotlineAction.add_shoutout):
        is_shoutout = body.action == HotlineAction.add_shoutout
        text = (
            p.get("tip_summary")
            or p.get("text")
            or p.get("shoutout")
            or "(caller left a message)"
        )
        topic = p.get("tip_topic") or p.get("topic") or ("shoutout" if is_shoutout else None)
        cur = conn.execute(
            "INSERT INTO tips (topic, text, caller_name, conversation_id, provisional) "
            "VALUES (?,?,?,?,1)",
            (topic, text, p.get("caller_name"), conv),
        )
        # A shoutout names a caller we now OWE a mention — set the debt explicitly
        # (docs/03 §7) so build_intent schedules it into a future talk slot even
        # when the caller gave an explicit topic (so topic-sniffing isn't enough).
        if is_shoutout and p.get("caller_name"):
            mem.upsert_caller(
                conn, p.get("caller_name"), topic=topic, shoutout_owed=True,
                bump_mention=False,
            )
        # docs/03 §4 — inject into the nearest PLANNED talk slot immediately.
        director.inject_tip(conn, int(cur.lastrowid))
        # Read it back by name when we have one — the strongest "I was heard"
        # beat — keeping the KOWL voice (warm, in-world, never a form receipt).
        name = (p.get("caller_name") or "").strip()
        if is_shoutout:
            confirmation = (
                f"Got it, {name} — I'll send your shoutout out over the airwaves tonight."
                if name
                else "Got that shoutout — I'll send it out over the airwaves tonight."
            )
        else:
            confirmation = (
                f"Thank you, {name} — I'll pass that along on air tonight."
                if name
                else "Got it — I'll pass that along on air tonight."
            )
        return HotlineClientToolResponse(
            ok=True,
            tip_id=int(cur.lastrowid),
            spoken_confirmation=confirmation,
        )

    # add_song_request
    desc = p.get("description") or p.get("song_request") or "a song for the night"
    cur = conn.execute(
        "INSERT INTO song_requests (description, title, artist, dedication, "
        "caller_name, is_explicit, conversation_id, provisional) "
        "VALUES (?,?,?,?,?,?,?,1)",
        (
            desc,
            p.get("title") or p.get("song_request"),
            p.get("artist"),
            p.get("dedication"),
            p.get("caller_name"),
            1 if p.get("is_explicit") else 0,
            conv,
        ),
    )
    # docs/03 §4 — library-match + assign/reserve a PLANNED music slot.
    director.inject_song_request(conn, int(cur.lastrowid))
    # Repeat the caller's OWN song + name back — the data is right here in the
    # payload, and hearing it named is what makes the request feel received.
    title = (p.get("title") or p.get("song_request") or "").strip()
    for_whom = (p.get("dedication") or p.get("caller_name") or "").strip()
    if title and for_whom:
        song_conf = f'"{title}" for {for_whom} — I\'ll see if I can find it out past the lake.'
    elif title:
        song_conf = f'"{title}" — I\'ll see if I can find it out past the lake for you.'
    elif for_whom:
        song_conf = f"For {for_whom} — I'll find something out past the lake to send your way."
    else:
        song_conf = "I'll see if I can find it out past the lake for you."
    return HotlineClientToolResponse(
        ok=True,
        song_request_id=int(cur.lastrowid),
        spoken_confirmation=song_conf,
    )


# ===========================================================================
# 2) POST-CALL WEBHOOK — durable, verify HMAC, then reconcile (merge, no dup).
# ===========================================================================


def _reconcile_tip(
    conn: sqlite3.Connection, conv_id: str | None, fields: dict
) -> int | None:
    """Merge/create the final tip for ``conv_id`` from data-collection fields.

    If a provisional tip exists → promote it in place (``provisional=0``) and
    COALESCE the typed fields; do NOT re-inject (it was injected mid-call). If
    none exists (webhook-first / no client tool) → CREATE the tip and inject it.
    Returns the tip id touched, or None when there's no tip content.
    """
    if not (fields.get("tip_summary") or fields.get("tip_topic")):
        return None

    existing = conn.execute(
        "SELECT id FROM tips WHERE conversation_id=? ORDER BY id LIMIT 1", (conv_id,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE tips SET topic=COALESCE(?, topic), text=COALESCE(?, text), "
            "caller_name=COALESCE(?, caller_name), provisional=0 WHERE id=?",
            (
                fields.get("tip_topic"),
                fields.get("tip_summary"),
                fields.get("caller_name"),
                existing["id"],
            ),
        )
        return int(existing["id"])

    cur = conn.execute(
        "INSERT INTO tips (topic, text, caller_name, conversation_id, provisional) "
        "VALUES (?,?,?,?,0)",
        (
            fields.get("tip_topic"),
            fields.get("tip_summary") or "(tip)",
            fields.get("caller_name"),
            conv_id,
        ),
    )
    # New typed tip (no provisional row to merge) — inject it now.
    director.inject_tip(conn, int(cur.lastrowid))
    return int(cur.lastrowid)


def _reconcile_song_request(
    conn: sqlite3.Connection, conv_id: str | None, fields: dict
) -> int | None:
    """Merge/create the final song request for ``conv_id``.

    Same reconciliation discipline as :func:`_reconcile_tip`: promote a provisional
    row in place without re-injecting, or create + inject when none exists. Returns
    the song-request id, or None when there's no song content.
    """
    if not fields.get("song_request"):
        return None

    existing = conn.execute(
        "SELECT id FROM song_requests WHERE conversation_id=? ORDER BY id LIMIT 1",
        (conv_id,),
    ).fetchone()
    is_explicit = 1 if fields.get("is_explicit") else 0
    if existing:
        conn.execute(
            "UPDATE song_requests SET description=COALESCE(?, description), "
            "artist=COALESCE(?, artist), caller_name=COALESCE(?, caller_name), "
            "is_explicit=?, provisional=0 WHERE id=?",
            (
                fields.get("song_request"),
                fields.get("artist"),
                fields.get("caller_name"),
                is_explicit,
                existing["id"],
            ),
        )
        return int(existing["id"])

    cur = conn.execute(
        "INSERT INTO song_requests (description, artist, caller_name, "
        "is_explicit, conversation_id, provisional) VALUES (?,?,?,?,?,0)",
        (
            fields.get("song_request"),
            fields.get("artist"),
            fields.get("caller_name"),
            is_explicit,
            conv_id,
        ),
    )
    # New typed song request — match + assign/reserve a music slot now.
    director.inject_song_request(conn, int(cur.lastrowid))
    return int(cur.lastrowid)


@router.post("/hotline/webhook")
async def webhook(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Durable ``post_call_transcription`` webhook → reconcile to typed records.

    501 if no webhook secret is configured (no agent wired yet, by design); 401 on
    a bad/missing/stale signature. On success returns the reconciled ids:
    ``{tips, song_requests, conversation_id}``.
    """
    if not elevenlabs_convai.webhook_secret_configured():
        raise HTTPException(
            status.HTTP_501_NOT_IMPLEMENTED,
            "ELEVENLABS_WEBHOOK_SECRET unset; no hotline agent wired yet",
        )
    raw = await request.body()
    sig = request.headers.get("elevenlabs-signature")
    if not elevenlabs_convai.verify_signature(raw, sig):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad signature")

    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "malformed JSON body")

    conv_id = elevenlabs_convai.extract_conversation_id(payload)
    analysis = elevenlabs_convai.extract_analysis(payload)
    fields = elevenlabs_convai.parse_data_collection(analysis)

    tip_id = _reconcile_tip(conn, conv_id, fields)
    song_id = _reconcile_song_request(conn, conv_id, fields)

    return {
        "ok": True,
        "conversation_id": conv_id,
        "tips": [tip_id] if tip_id is not None else [],
        "song_requests": [song_id] if song_id is not None else [],
    }


# ===========================================================================
# 3) PULL FALLBACK — proxy the EL GET-conversation endpoint (needs API key).
# ===========================================================================


@router.get("/hotline/conversations/{conversation_id}")
async def get_conversation(conversation_id: str) -> dict:
    """Pull-based fallback — proxy the EL GET-conversation endpoint.

    Returns ``analysis.data_collection_results`` (the same typed fields the webhook
    would deliver) plus the raw conversation. Needs ``ELEVENLABS_API_KEY``; returns
    a clear 503 if unconfigured (used when there's no public webhook URL).
    """
    if not elevenlabs_convai.api_key_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "ELEVENLABS_API_KEY unset; cannot pull conversation (configure a key "
            "or run the webhook path instead)",
        )
    try:
        conversation = await elevenlabs_convai.fetch_conversation(conversation_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"failed to fetch conversation: {exc}")

    analysis = elevenlabs_convai.extract_analysis(conversation)
    return {
        "conversation_id": conversation_id,
        "data_collection_results": elevenlabs_convai.parse_data_collection(analysis),
        "conversation": conversation,
    }


# ===========================================================================
# Manual / admin intake (unchanged contract).
# ===========================================================================


@router.post("/hotline/tips", response_model=Tip, status_code=status.HTTP_201_CREATED)
def manual_tip(body: TipCreate, conn: sqlite3.Connection = Depends(get_db)) -> Tip:
    cur = conn.execute(
        "INSERT INTO tips (topic, text, caller_name, conversation_id) VALUES (?,?,?,?)",
        (body.topic, body.text, body.caller_name, body.conversation_id),
    )
    director.inject_tip(conn, int(cur.lastrowid))
    row = conn.execute("SELECT * FROM tips WHERE id=?", (cur.lastrowid,)).fetchone()
    return Tip(**dict(row))


@router.post(
    "/hotline/song-requests",
    response_model=SongRequest,
    status_code=status.HTTP_201_CREATED,
)
def manual_song_request(
    body: SongRequestCreate, conn: sqlite3.Connection = Depends(get_db)
) -> SongRequest:
    cur = conn.execute(
        "INSERT INTO song_requests (description, title, artist, dedication, "
        "caller_name, is_explicit, conversation_id) VALUES (?,?,?,?,?,?,?)",
        (
            body.description,
            body.title,
            body.artist,
            body.dedication,
            body.caller_name,
            1 if body.is_explicit else 0,
            body.conversation_id,
        ),
    )
    director.inject_song_request(conn, int(cur.lastrowid))
    row = conn.execute(
        "SELECT * FROM song_requests WHERE id=?", (cur.lastrowid,)
    ).fetchone()
    d = dict(row)
    d["is_explicit"] = bool(d.get("is_explicit"))
    return SongRequest(**d)
