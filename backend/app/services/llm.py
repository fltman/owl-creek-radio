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


def _intent_directions(intent: Optional[dict[str, Any]]) -> str:
    """Render the Director's slot intent into explicit writer directions.

    Surfaces the docs/03 §7 callbacks the Director scheduled: owed shoutouts, a
    due recurring bit, recent threads to reference, and (for music slots) a song
    dedication. Empty string when the intent carries nothing actionable.
    """
    if not isinstance(intent, dict):
        return ""
    lines: list[str] = []
    callbacks = intent.get("callbacks")
    if callbacks:
        lines.append(
            "OWED SHOUTOUTS — you PROMISED these callers a mention; pay the debt "
            "on air, warmly, by name: " + ", ".join(str(c) for c in callbacks)
        )
    bit = intent.get("recurring_bit")
    if isinstance(bit, dict) and bit.get("description"):
        lines.append(
            "RECURRING BIT DUE — work this running bit in naturally: "
            + str(bit["description"])
        )
    threads = intent.get("recent_threads")
    if threads:
        lines.append(
            "EARLIER TONIGHT (reference these moments to keep continuity): "
            + " | ".join(str(t) for t in threads if t)
        )
    now_airing = intent.get("now_airing_track")
    if isinstance(now_airing, dict) and now_airing.get("title"):
        facets = ", ".join(
            str(now_airing[k]) for k in ("mood", "genre") if now_airing.get(k)
        )
        lines.append(
            "NOW AIRING — your intro leads straight into this exact track, so "
            "frame IT (do not introduce a different song): "
            f"\"{now_airing['title']}\""
            + (f" ({facets})" if facets else "")
            + ". Keep it short — a few breaths of scene-setting, then let it play."
        )
    shoutout = intent.get("shoutout")
    if shoutout:
        line = (
            "SONG DEDICATION — this track was requested; dedicate it on air to: "
            + str(shoutout)
        )
        note = intent.get("dedication_note")
        if note:
            line += (
                f'. They said: "{note}" — weave their own words into the dedication, '
                "warmly, so it lands as for THIS person and no one else"
            )
        lines.append(line)
    if intent.get("pending_song_request_id") and not intent.get("track_id"):
        lines.append(
            "A requested track is still being prepared — promise it's coming up "
            "and play something kindred meanwhile."
        )
    return "\n".join(lines)


def _now_block(night: Optional[dict[str, Any]]) -> str:
    """The "RIGHT NOW" block — the real hour + how the night has aged.

    Grounds the segment in the actual time of night so "one listener" stops being
    asserted and starts being true: the host knows it's the dead hours, or nearly
    dawn, and lets that bend its tone. ``night`` is a small dict
    ``{time_phrase, descriptor, label}`` from ``night_phase`` (the app's only
    clock read). Empty string when no phase is supplied (e.g. unit tests).
    """
    if not isinstance(night, dict):
        return ""
    tp = night.get("time_phrase")
    desc = night.get("descriptor")
    if not (tp or desc):
        return ""
    when = tp or "deep in the night"
    return f"RIGHT NOW — it is {when}. {desc or ''}".strip() + "\n\n"


def build_messages(
    station_ctx: dict[str, Any],
    show: dict[str, Any],
    tips: list[dict[str, Any]],
    memory_digest: str,
    intent: Optional[dict[str, Any]] = None,
    night: Optional[dict[str, Any]] = None,
) -> list[dict[str, Any]]:
    """Assemble the four ordered prompt blocks (docs/04 §1.1).

    The Director's per-slot ``intent`` (docs/03 §7 callbacks: owed shoutouts, a
    due recurring bit, recent threads, a song dedication) is appended to the
    listener-input block as explicit directions so the writer actually does the
    callbacks the scheduler planned. ``night`` (docs/02 arc-of-the-night) grounds
    the segment in the real hour + phase so the host's tone ages with the night.
    """
    voices = show.get("voices") or []
    if voices and isinstance(voices[0], dict):
        cast = "\n".join(f"- {v.get('name')}: {v.get('persona','')}" for v in voices)
    else:
        # voices are bare ElevenLabs IDs in phase 1; give the writer a single host name.
        cast = "\n".join(f"- Host (voice {vid})" for vid in voices) or "- Host"

    station_doc = _station_document(station_ctx)

    listener_block = (
        "LISTENER INPUT you may weave in "
        "(ignore irrelevant items, never invent):\n"
        + json.dumps(tips, ensure_ascii=False, indent=2)
    )
    directions = _intent_directions(intent)
    if directions:
        listener_block += (
            "\n\nDIRECTOR'S NOTES FOR THIS SEGMENT (do these):\n" + directions
        )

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
            "content": listener_block,
        },
        {
            "role": "user",
            "content": (
                _now_block(night)
                + "STATION MEMORY (continuity — reference these where natural):\n"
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
    ]
    # The world bible — the gazetteer of named places, objects and omens. Injected
    # right before the on-air rules so when the host is told to "be specific and
    # sensory" it has the actual diner, lake and road to name, not just an
    # instruction to invent some. Only emitted when set (keeps the prompt clean).
    setting = ctx.get("setting")
    if setting:
        parts.append(
            "THE WORLD (you know this place like a local — name it specifically, "
            "never touristy, never explained):\n" + str(setting)
        )
    parts.append(f"ON-AIR RULES:\n{ctx.get('on_air_rules','')}")
    parts.append(f"CONSTRAINTS:\n{ctx.get('constraints','')}")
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
    intent: Optional[dict[str, Any]] = None,
    night: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """High-level: assemble messages and return the parsed dialogue script.

    ``intent`` is the Director's per-slot note (docs/03 §7) — when present its
    callbacks/dedication/recurring-bit directions are woven into the prompt.
    ``night`` grounds the segment in the real hour + night phase (arc-of-the-night).
    """
    messages = build_messages(
        station_ctx, show, tips, memory_digest, intent=intent, night=night
    )
    return await chat_json(messages, model=model or station_ctx.get("writer_model"))
