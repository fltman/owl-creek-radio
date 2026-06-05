"""ElevenLabs TTS via the official ``elevenlabs`` SDK.

One ``speech`` utterance → one ``text_to_speech.convert`` call with the
speaker's voice id, ``model_id=ELEVENLABS_TTS_MODEL`` (eleven_v3), inline
emotion tags preserved verbatim, ``output_format='pcm_44100'``. We wrap the raw
PCM in a WAV header so ffmpeg can ingest it directly.
"""

from __future__ import annotations

import io
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from ..config import settings

# pcm_44100 = 16-bit signed little-endian, 44.1 kHz, mono.
PCM_SAMPLE_RATE = 44100
PCM_SAMPLE_WIDTH = 2  # bytes (16-bit)
PCM_CHANNELS = 1


@lru_cache
def _client():
    """Lazily build the ElevenLabs client (so import never needs a key)."""
    from elevenlabs.client import ElevenLabs

    return ElevenLabs(api_key=settings.ELEVENLABS_API_KEY)


def _pcm_to_wav_bytes(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(PCM_CHANNELS)
        wf.setsampwidth(PCM_SAMPLE_WIDTH)
        wf.setframerate(PCM_SAMPLE_RATE)
        wf.writeframes(pcm)
    return buf.getvalue()


def synthesize_pcm(
    text: str,
    voice_id: str,
    model_id: Optional[str] = None,
    stability: float = 0.4,
    similarity_boost: float = 0.8,
) -> bytes:
    """Return raw PCM bytes for one utterance (emotion tags kept inline)."""
    client = _client()
    audio = client.text_to_speech.convert(
        voice_id=voice_id,
        model_id=model_id or settings.ELEVENLABS_TTS_MODEL,
        text=text,
        output_format="pcm_44100",
        voice_settings={"stability": stability, "similarity_boost": similarity_boost},
    )
    # The SDK returns a generator of byte chunks.
    if isinstance(audio, (bytes, bytearray)):
        return bytes(audio)
    return b"".join(chunk for chunk in audio)


def render_utterance_wav(
    item: dict[str, Any],
    voice_id: str,
    out_path: Path,
    model_id: Optional[str] = None,
    *,
    stability: float = 0.4,
    similarity_boost: float = 0.8,
) -> Path:
    """Synthesize one timeline speech item → a 44.1 kHz mono WAV at ``out_path``.

    ``stability`` is the eleven_v3 expressivity dial — lower is more emotional /
    breathy / variable (the intimate late-night register), higher is steadier
    (a ceremonial ident, a composed anchor). The renderer sets it per show type.
    """
    text = item["text"]  # tags kept inline, by design
    pcm = synthesize_pcm(
        text, voice_id, model_id=model_id,
        stability=stability, similarity_boost=similarity_boost,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(_pcm_to_wav_bytes(pcm))
    return out_path
