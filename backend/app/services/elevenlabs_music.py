"""ElevenLabs Music via the official SDK (``music.compose_detailed``).

Content-addressed caching: every generation is keyed by
``prompt_hash = sha256(normalized_prompt + length_ms + format)``. Before paying
for a generation, callers look the hash up in ``music_tracks``; a hit reuses the
existing file forever. This module owns the API call + file write + hash;
DB bookkeeping lives in the music router / music_matcher.

NOTE: unused by the phase-1 talk render path (talk = TTS only). Implemented so
phase-4 music generation works without further wiring.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from ..config import settings


@lru_cache
def _client():
    from elevenlabs.client import ElevenLabs

    return ElevenLabs(api_key=settings.ELEVENLABS_API_KEY)


def prompt_hash(prompt: str, music_length_ms: int, output_format: str) -> str:
    """Cache key = sha256 of normalized prompt + length + format."""
    norm = " ".join(prompt.split()).strip().lower()
    payload = f"{norm}|{int(music_length_ms)}|{output_format}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class MusicGenerationDisabled(RuntimeError):
    """Raised when a paid Music compose is attempted while it is hard-disabled.

    The paid ElevenLabs Music call must NEVER fire in a dry-run/test context or
    when the operator has switched generation off. This is the last-line guard at
    the API boundary itself, so no caller (router, background task, or test) can
    spend money by accident — it fires before the client is ever built.
    """


def compose(
    prompt: str,
    music_length_ms: int,
    out_path: Path,
    output_format: Optional[str] = None,
    force_instrumental: bool = True,
    model_id: Optional[str] = None,
) -> dict[str, Any]:
    """Generate one track, write the audio to ``out_path``.

    Returns a dict ``{prompt_hash, output_format, composition_plan?}`` for the
    caller to persist into ``music_tracks``.

    GUARD: refuses to run (raising :class:`MusicGenerationDisabled`) whenever
    ``RENDER_DRY_RUN`` is on or ``MUSIC_GEN_ENABLED`` is off — the paid call is
    physically unreachable in dry-run/tests, independent of any caller-side gate.
    """
    if settings.RENDER_DRY_RUN or not settings.MUSIC_GEN_ENABLED:
        raise MusicGenerationDisabled(
            "ElevenLabs Music compose is disabled "
            f"(RENDER_DRY_RUN={settings.RENDER_DRY_RUN}, "
            f"MUSIC_GEN_ENABLED={settings.MUSIC_GEN_ENABLED})"
        )
    fmt = output_format or settings.ELEVENLABS_MUSIC_OUTPUT_FORMAT
    client = _client()
    result = client.music.compose_detailed(
        prompt=prompt,
        music_length_ms=int(music_length_ms),
        model_id=model_id or settings.ELEVENLABS_MUSIC_MODEL,
        output_format=fmt,
        force_instrumental=force_instrumental,
    )

    # compose_detailed returns an object exposing the audio stream + the
    # composition plan/metadata. Audio may live on `.audio` (iterable of bytes).
    audio = getattr(result, "audio", result)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "wb") as f:
        if isinstance(audio, (bytes, bytearray)):
            f.write(audio)
        else:
            for chunk in audio:
                f.write(chunk)

    plan = None
    for attr in ("composition_plan", "json", "metadata"):
        val = getattr(result, attr, None)
        if val is not None:
            plan = val if isinstance(val, (dict, list, str)) else str(val)
            break

    return {
        "prompt_hash": prompt_hash(prompt, music_length_ms, fmt),
        "output_format": fmt,
        "composition_plan": plan,
    }
