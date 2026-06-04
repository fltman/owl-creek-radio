"""OpenRouter chat client (httpx).

Calls ``{OPENROUTER_BASE_URL}/chat/completions`` with the configured writer /
director model and returns the parsed JSON object the model emits. The prompt
structure follows docs/04 §Stage 1: four ordered blocks
(station-context system, show system, tips user, memory user) with the output
contract appended to the final user turn.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx

from ..config import settings

# The structured dialogue contract the writer model must emit (docs/04 §1.2).
OUTPUT_CONTRACT = """
Return ONLY valid JSON, no markdown fence:
{
  "segment_title": "string",
  "music": {
    "bed":   { "mood": "dread-soaked twin-peaks jazz", "tempo": "slow", "request_id": null },
    "jingle": "station_id_eerie"
  },
  "timeline": [
    { "kind": "speech", "speaker": "SPEAKER_NAME", "emotion": "[hushed]",
      "text": "[hushed] Inline emotion tags MUST be kept in the text." },
    { "kind": "music_solo", "seconds": 4 }
  ]
}
Use ONLY the cast speakers listed. Keep eleven_v3 emotion tags inline in each
speech "text". For a talk/news/weather/commercial/station_id show with no music
bed available, you may omit "music" or set it to null and use only speech items.
"""


def build_messages(
    station_ctx: dict[str, Any],
    show: dict[str, Any],
    tips: list[dict[str, Any]],
    memory_digest: str,
) -> list[dict[str, Any]]:
    """Assemble the four ordered prompt blocks (docs/04 §1.1)."""
    voices = show.get("voices") or []
    if voices and isinstance(voices[0], dict):
        cast = "\n".join(f"- {v.get('name')}: {v.get('persona','')}" for v in voices)
    else:
        # voices are bare ElevenLabs IDs in phase 1; give the writer a single host name.
        cast = "\n".join(f"- Host (voice {vid})" for vid in voices) or "- Host"

    station_doc = _station_document(station_ctx)

    return [
        {"role": "system", "content": station_doc},
        {
            "role": "system",
            "content": (
                f"SHOW: {show.get('name')} ({show.get('type')})\n"
                f"TARGET LENGTH: ~{show.get('duration_sec', 180)}s of spoken audio.\n"
                f"CAST (use ONLY these speakers):\n{cast}\n\n"
                f"FORMAT/TONE:\n{show.get('prompt','')}"
            ),
        },
        {
            "role": "user",
            "content": (
                "LISTENER INPUT you may weave in "
                "(ignore irrelevant items, never invent):\n"
                + json.dumps(tips, ensure_ascii=False, indent=2)
            ),
        },
        {
            "role": "user",
            "content": (
                "STATION MEMORY (continuity — reference these where natural):\n"
                + (memory_digest or "(no prior memory yet)")
                + "\n\n"
                + OUTPUT_CONTRACT
            ),
        },
    ]


def _station_document(ctx: dict[str, Any]) -> str:
    parts = [
        f"STATION: {ctx.get('name','Owl Creek Radio')} ({ctx.get('call_sign','')})",
        f"SLOGAN: {ctx.get('slogan','')}",
        f"CITY/SETTING: {ctx.get('city','')}",
        f"MOOD: {ctx.get('mood','')}",
        f"ERA: {ctx.get('era','')}",
        f"LANGUAGE: {ctx.get('language','en')}",
        f"ON-AIR RULES:\n{ctx.get('on_air_rules','')}",
        f"CONSTRAINTS:\n{ctx.get('constraints','')}",
    ]
    return "\n\n".join(p for p in parts if p)


_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE)
# Trailing comma before a closing } or ] (a common LLM defect).
_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def _strip_js_comments(text: str) -> str:
    """Remove // line comments and /* */ block comments outside of strings.

    The OUTPUT_CONTRACT example uses `//` annotations; some models echo that
    style into their output, which is invalid JSON. We strip comments while
    respecting string literals so we never gut a `//` inside text.
    """
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    quote = ""
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                in_str = False
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = True
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _try_loads(s: str) -> dict[str, Any] | None:
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return None


def _extract_json(text: str) -> dict[str, Any]:
    """Best-effort JSON parse: strip fences, comments, trailing commas, prose."""
    cleaned = _FENCE_RE.sub("", text).strip()

    # Narrow to the first balanced {...} block (drops any leading/trailing prose).
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    candidate = cleaned[start : end + 1] if (start != -1 and end > start) else cleaned

    for variant in (
        candidate,
        _strip_js_comments(candidate),
        _TRAILING_COMMA_RE.sub(r"\1", _strip_js_comments(candidate)),
    ):
        parsed = _try_loads(variant)
        if parsed is not None:
            return parsed

    raise ValueError(f"LLM did not return parseable JSON: {text[:300]!r}")


async def chat_json(
    messages: list[dict[str, Any]],
    model: Optional[str] = None,
    temperature: float = 0.9,
    max_tokens: int = 8000,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """POST messages to OpenRouter, return the parsed JSON content object.

    ``max_tokens`` is generous (a 240s talk segment is a lot of text — a tight
    limit truncates the JSON mid-array). We also ask for JSON output mode so the
    model never wraps the object in prose or markdown.
    """
    model = model or settings.WRITER_MODEL
    url = f"{settings.OPENROUTER_BASE_URL.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://localhost:8090",
        "X-Title": "Owl Creek Radio",
    }
    body: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=body)
        if resp.status_code == 400:
            # Some models reject response_format; retry without it.
            body.pop("response_format", None)
            resp = await client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()
    choice = data["choices"][0]
    content = choice["message"]["content"]
    if choice.get("finish_reason") == "length":
        # Truncated output — surface a clear error so the slot is retried.
        raise ValueError(
            "LLM response truncated (finish_reason=length); raise max_tokens"
        )
    return _extract_json(content)


async def write_script(
    station_ctx: dict[str, Any],
    show: dict[str, Any],
    tips: list[dict[str, Any]],
    memory_digest: str,
    model: Optional[str] = None,
) -> dict[str, Any]:
    """High-level: assemble messages and return the parsed dialogue script."""
    messages = build_messages(station_ctx, show, tips, memory_digest)
    return await chat_json(messages, model=model or station_ctx.get("writer_model"))
