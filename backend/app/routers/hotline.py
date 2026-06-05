"""Hotline intake (ElevenLabs Conversational AI).

Three paths (docs/02 §hotline):
  * POST /hotline/client-tool — real-time client-tool sink (instant UI). Writes
    a provisional row keyed by conversation_id; returns a spoken_confirmation.
  * POST /hotline/webhook — durable signed post-call webhook. Verifies HMAC,
    promotes provisional rows to typed records. 501 if secret unset (phase 1:
    no agent wired yet). 401 on bad signature.
  * POST /hotline/tips | /hotline/song-requests — manual/admin intake.
  * GET /hotline/conversations/{id} — pull-based fallback (proxy EL).
"""

from __future__ import annotations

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

router = APIRouter()


@router.post("/hotline/client-tool", response_model=HotlineClientToolResponse)
def client_tool(
    body: HotlineClientTool, conn: sqlite3.Connection = Depends(get_db)
) -> HotlineClientToolResponse:
    """Real-time client-tool sink — writes a provisional row keyed by conversation_id."""
    p = body.payload or {}
    conv = body.conversation_id

    if body.action in (HotlineAction.add_tip, HotlineAction.add_shoutout):
        text = (
            p.get("tip_summary")
            or p.get("text")
            or p.get("shoutout")
            or "(caller left a message)"
        )
        cur = conn.execute(
            "INSERT INTO tips (topic, text, caller_name, conversation_id) "
            "VALUES (?,?,?,?)",
            (p.get("tip_topic") or p.get("topic"), text, p.get("caller_name"), conv),
        )
        # docs/03 §4 — inject into the nearest PLANNED talk slot immediately.
        director.inject_tip(conn, int(cur.lastrowid))
        return HotlineClientToolResponse(
            ok=True,
            tip_id=int(cur.lastrowid),
            spoken_confirmation="Got it — I'll pass that along on air tonight.",
        )

    # add_song_request
    desc = p.get("song_request") or p.get("description") or "a song for the night"
    cur = conn.execute(
        "INSERT INTO song_requests (description, title, artist, caller_name, "
        "is_explicit, conversation_id) VALUES (?,?,?,?,?,?)",
        (
            desc,
            p.get("title") or p.get("song_request"),
            p.get("artist"),
            p.get("caller_name"),
            1 if p.get("is_explicit") else 0,
            conv,
        ),
    )
    # docs/03 §4 — library-match + assign/reserve a PLANNED music slot.
    director.inject_song_request(conn, int(cur.lastrowid))
    return HotlineClientToolResponse(
        ok=True,
        song_request_id=int(cur.lastrowid),
        spoken_confirmation="I'll see if I can find it out past the lake for you.",
    )


@router.post("/hotline/webhook")
async def webhook(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> dict:
    """Durable post-call webhook. 501 if no secret; 401 on bad signature."""
    if not elevenlabs_convai.webhook_secret_configured():
        raise HTTPException(
            status.HTTP_501_NOT_IMPLEMENTED,
            "ELEVENLABS_WEBHOOK_SECRET unset; no hotline agent wired yet",
        )
    raw = await request.body()
    sig = request.headers.get("elevenlabs-signature")
    if not elevenlabs_convai.verify_signature(raw, sig):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "bad signature")

    import json

    payload = json.loads(raw)
    conv_id = (
        payload.get("conversation_id")
        or payload.get("data", {}).get("conversation_id")
    )
    analysis = payload.get("analysis") or payload.get("data", {}).get("analysis", {})
    fields = elevenlabs_convai.parse_data_collection(analysis)

    promoted = {"tips": 0, "song_requests": 0}
    # Promote / merge by conversation_id (reconciliation key).
    if fields.get("tip_summary") or fields.get("tip_topic"):
        existing = conn.execute(
            "SELECT id FROM tips WHERE conversation_id=? LIMIT 1", (conv_id,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE tips SET topic=COALESCE(?, topic), text=COALESCE(?, text), "
                "caller_name=COALESCE(?, caller_name) WHERE id=?",
                (
                    fields.get("tip_topic"),
                    fields.get("tip_summary"),
                    fields.get("caller_name"),
                    existing["id"],
                ),
            )
        else:
            cur = conn.execute(
                "INSERT INTO tips (topic, text, caller_name, conversation_id) "
                "VALUES (?,?,?,?)",
                (
                    fields.get("tip_topic"),
                    fields.get("tip_summary") or "(tip)",
                    fields.get("caller_name"),
                    conv_id,
                ),
            )
            # New typed tip (no provisional row to merge) — inject it now.
            director.inject_tip(conn, int(cur.lastrowid))
        promoted["tips"] += 1

    if fields.get("song_request"):
        existing = conn.execute(
            "SELECT id FROM song_requests WHERE conversation_id=? LIMIT 1", (conv_id,)
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE song_requests SET description=COALESCE(?, description), "
                "artist=COALESCE(?, artist), caller_name=COALESCE(?, caller_name), "
                "is_explicit=? WHERE id=?",
                (
                    fields.get("song_request"),
                    fields.get("artist"),
                    fields.get("caller_name"),
                    1 if fields.get("is_explicit") else 0,
                    existing["id"],
                ),
            )
        else:
            cur = conn.execute(
                "INSERT INTO song_requests (description, artist, caller_name, "
                "is_explicit, conversation_id) VALUES (?,?,?,?,?)",
                (
                    fields.get("song_request"),
                    fields.get("artist"),
                    fields.get("caller_name"),
                    1 if fields.get("is_explicit") else 0,
                    conv_id,
                ),
            )
            # New typed song request — match + assign/reserve a music slot now.
            director.inject_song_request(conn, int(cur.lastrowid))
        promoted["song_requests"] += 1

    return {"ok": True, "conversation_id": conv_id, "promoted": promoted}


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


@router.get("/hotline/conversations/{conversation_id}")
async def get_conversation(conversation_id: str) -> dict:
    """Pull-based fallback — proxy the EL GET-conversation endpoint."""
    try:
        return await elevenlabs_convai.fetch_conversation(conversation_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"failed to fetch conversation: {exc}")
