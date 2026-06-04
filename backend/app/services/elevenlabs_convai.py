"""ElevenLabs Conversational AI (hotline) — webhook verify + pull fallback.

The hotline has three intake paths (docs/02 §6): a real-time client tool
(instant UI), a durable signed post-call webhook (typed record), and a
pull-based fallback that proxies the GET-conversation endpoint. Webhook HMAC
verification is implemented; if ``ELEVENLABS_WEBHOOK_SECRET`` is unset the
router returns 501 (no agent wired yet, by design in phase 1).
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any, Optional

from ..config import settings


def webhook_secret_configured() -> bool:
    return bool(settings.ELEVENLABS_WEBHOOK_SECRET)


def verify_signature(payload: bytes, signature_header: Optional[str]) -> bool:
    """Verify the ``elevenlabs-signature`` HMAC.

    ElevenLabs sends ``t=<unix>,v0=<hex_hmac_sha256>`` over ``"{t}.{body}"``.
    We accept either that compound form or a bare hex digest for robustness.
    """
    secret = settings.ELEVENLABS_WEBHOOK_SECRET
    if not secret or not signature_header:
        return False

    timestamp = None
    provided = None
    for part in signature_header.split(","):
        part = part.strip()
        if part.startswith("t="):
            timestamp = part[2:]
        elif part.startswith("v0="):
            provided = part[3:]
    if provided is None:
        provided = signature_header.strip()

    signed = f"{timestamp}.{payload.decode('utf-8')}".encode() if timestamp else payload
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def parse_data_collection(analysis: dict[str, Any]) -> dict[str, Any]:
    """Extract the configured data-collection items from a webhook payload.

    Items: song_request, artist, caller_name, is_explicit, tip_topic,
    tip_summary (docs/02). Values live under
    ``analysis.data_collection_results[<key>].value``.
    """
    results = (analysis or {}).get("data_collection_results", {}) or {}
    out: dict[str, Any] = {}
    for key, item in results.items():
        if isinstance(item, dict):
            out[key] = item.get("value")
        else:
            out[key] = item
    return out


async def fetch_conversation(conversation_id: str) -> dict[str, Any]:
    """Pull-based fallback: proxy the EL GET-conversation endpoint."""
    import httpx

    url = (
        "https://api.elevenlabs.io/v1/convai/conversations/"
        f"{conversation_id}"
    )
    headers = {"xi-api-key": settings.ELEVENLABS_API_KEY}
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()
