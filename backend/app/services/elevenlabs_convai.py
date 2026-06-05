"""ElevenLabs Conversational AI (hotline) — webhook verify + pull fallback.

The hotline has three intake paths (docs/02 §6, docs/05 §2):

  * a real-time **client tool** (instant on-air UI) — writes a *provisional* row
    keyed on ``conversation_id`` and injects it immediately;
  * a durable signed **post-call webhook** (``post_call_transcription``) — verifies
    the ``elevenlabs-signature`` HMAC + timestamp, then *reconciles* the provisional
    rows into final typed records (merge on ``conversation_id``, never duplicate);
  * a **pull fallback** that proxies the GET-conversation REST endpoint when no
    public webhook URL is available.

This module owns the verification + parsing primitives. The HMAC check mirrors the
ElevenLabs SDK ``construct_event(raw, sig, secret)`` scheme (``t=<unix>,v0=<hmac>``
over ``"{t}.{body}"``) but is implemented directly so it's unit-testable with a
mocked signature and needs no live agent.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, Optional

from ..config import settings

# Reject webhooks whose signed timestamp is older than this (replay window). The
# ElevenLabs SDK uses 30 minutes; we mirror that. A signature with no ``t=`` part
# (bare hex digest, accepted for robustness) skips the freshness check.
WEBHOOK_TOLERANCE_SECONDS = 30 * 60


def webhook_secret_configured() -> bool:
    return bool(settings.ELEVENLABS_WEBHOOK_SECRET)


def api_key_configured() -> bool:
    """True when an ElevenLabs API key is set (needed for the pull fallback)."""
    return bool(settings.ELEVENLABS_API_KEY)


def _parse_signature_header(signature_header: str) -> tuple[Optional[str], Optional[str]]:
    """Split an ``elevenlabs-signature`` header into ``(timestamp, hex_hmac)``.

    Accepts the compound SDK form ``t=<unix>,v0=<hex>`` (order-insensitive) or a
    bare hex digest (``timestamp`` is then ``None``).
    """
    timestamp: Optional[str] = None
    provided: Optional[str] = None
    for part in signature_header.split(","):
        part = part.strip()
        if part.startswith("t="):
            timestamp = part[2:]
        elif part.startswith("v0="):
            provided = part[3:]
    if provided is None:
        provided = signature_header.strip()
    return timestamp, provided


def verify_signature(
    payload: bytes,
    signature_header: Optional[str],
    *,
    tolerance_seconds: int = WEBHOOK_TOLERANCE_SECONDS,
) -> bool:
    """Verify the ``elevenlabs-signature`` HMAC (and timestamp freshness).

    ElevenLabs signs ``"{t}.{body}"`` with HMAC-SHA256 over the webhook secret and
    sends ``t=<unix>,v0=<hex_hmac>``. We recompute and constant-time compare. When
    a ``t=`` part is present we also reject signatures older than
    ``tolerance_seconds`` (replay protection); a bare hex digest skips that check.
    Returns ``False`` (never raises) for any missing/garbled input so the router
    can answer a clean ``401``.
    """
    secret = settings.ELEVENLABS_WEBHOOK_SECRET
    if not secret or not signature_header:
        return False

    timestamp, provided = _parse_signature_header(signature_header)
    if not provided:
        return False

    # Freshness: only enforced when the header carries a numeric timestamp.
    if timestamp is not None:
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            return False
        if abs(time.time() - ts) > tolerance_seconds:
            return False

    signed = (
        f"{timestamp}.{payload.decode('utf-8')}".encode()
        if timestamp is not None
        else payload
    )
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def sign_payload(payload: bytes, *, timestamp: Optional[int] = None) -> str:
    """Build a valid ``elevenlabs-signature`` header for ``payload``.

    Used by the test-suite (and any local replay tooling) to forge a signature the
    way ElevenLabs would, so the webhook path is verifiable without a live agent.
    Returns ``t=<unix>,v0=<hex>``.
    """
    secret = settings.ELEVENLABS_WEBHOOK_SECRET or ""
    if timestamp is None:
        timestamp = int(time.time())
    signed = f"{timestamp}.{payload.decode('utf-8')}".encode()
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v0={digest}"


def parse_data_collection(analysis: dict[str, Any]) -> dict[str, Any]:
    """Extract the configured data-collection items from a webhook payload.

    Items (docs/02): ``song_request``, ``artist``, ``caller_name``,
    ``is_explicit``, ``tip_topic``, ``tip_summary``. Each value lives under
    ``analysis.data_collection_results[<key>].value`` (an item dict); we tolerate a
    bare scalar too. ``None``-valued items are dropped so MERGE/``COALESCE`` in the
    reconciler never clobbers a good provisional field with an empty webhook field.
    """
    results = (analysis or {}).get("data_collection_results", {}) or {}
    out: dict[str, Any] = {}
    for key, item in results.items():
        value = item.get("value") if isinstance(item, dict) else item
        if value is not None:
            out[key] = value
    return out


def extract_conversation_id(payload: dict[str, Any]) -> Optional[str]:
    """Pull the conversation id from a webhook body (top-level or nested in data)."""
    return payload.get("conversation_id") or (payload.get("data") or {}).get(
        "conversation_id"
    )


def extract_analysis(payload: dict[str, Any]) -> dict[str, Any]:
    """Pull the analysis block from a webhook body (top-level or nested in data)."""
    return payload.get("analysis") or (payload.get("data") or {}).get("analysis") or {}


async def fetch_conversation(conversation_id: str) -> dict[str, Any]:
    """Pull-based fallback: proxy the EL GET-conversation endpoint.

    Caller must guard on :func:`api_key_configured` first (this raises a clear
    error if no key is set). Returns the raw conversation JSON (transcript +
    ``analysis.data_collection_results``).
    """
    import httpx

    if not api_key_configured():
        raise RuntimeError("ELEVENLABS_API_KEY unset; cannot pull conversation")

    url = (
        "https://api.elevenlabs.io/v1/convai/conversations/"
        f"{conversation_id}"
    )
    headers = {"xi-api-key": settings.ELEVENLABS_API_KEY}
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()
