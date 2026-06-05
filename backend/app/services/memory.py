"""Station memory: continuity doc + append-only event log.

The renderer reads a compact digest of memory on every script gen; the post-air
hook appends events and merges state after a segment airs (docs/03 §7).

The ``station_memory.state`` JSON carries (docs/03 §7) the keys that make the
host feel like it remembers the night — all keyed by *slot distance*, never a
wall clock:

  * ``callers``        — ``{name -> {last_heard_slot, topic, shoutout_owed,
                          mention_count}}`` (a returning caller is recognised; an
                          owed shoutout is a debt the Director schedules)
  * ``running_bits``   — ``[{id, description, last_used_slot, recurrence_target}]``
                          (recurring Glassfall textures that recur at a felt cadence)
  * ``recent_threads`` — ``[{summary, slot_index}]`` (a bounded rolling window so
                          the host can reference "earlier tonight")
  * ``pending``        — ``{tips: [...], requests: [...]}`` (promised-on-air, not
                          yet aired)

All updates are HEURISTIC and DETERMINISTIC (no LLM) so verification is free.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

MAX_THREAD_WINDOW = 12
MAX_EVENTS_IN_DIGEST = 10

# Digest bounds (token-sane): how much continuity to surface to the writer.
DIGEST_RECENT_THREADS = 5
DIGEST_KNOWN_CALLERS = 6


def read_state(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT state FROM station_memory WHERE id=1").fetchone()
    if not row:
        return {}
    try:
        return json.loads(row["state"] or "{}")
    except json.JSONDecodeError:
        return {}


def write_state(conn: sqlite3.Connection, state: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE station_memory SET state=?, "
        "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=1",
        (json.dumps(state, ensure_ascii=False),),
    )


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``patch`` into ``base`` IN PLACE (dicts only).

    Nested dicts merge key-by-key (so a partial ``{"callers": {"Ruth": {...}}}``
    PUT updates Ruth without clobbering the other callers or the rest of state).
    Lists and scalars in ``patch`` replace the value at that key wholesale — a
    caller who wants to *replace* ``running_bits`` sends the whole list.
    """
    for key, val in patch.items():
        if (
            key in base
            and isinstance(base[key], dict)
            and isinstance(val, dict)
        ):
            _deep_merge(base[key], val)
        else:
            base[key] = val
    return base


def merge_state(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge ``patch`` into the stored state and persist.

    A partial PUT (e.g. only ``{"pending": {"tips": [...]}}``) merges nested dicts
    key-by-key so it never clobbers sibling keys (the other callers, the running
    bits, the recent-thread window) — robust against the admin PUT /memory path.
    """
    state = read_state(conn)
    _deep_merge(state, patch or {})
    write_state(conn, state)
    return state


def upsert_caller(
    conn: sqlite3.Connection,
    name: str | None,
    *,
    topic: str | None = None,
    shoutout_owed: bool | None = None,
    last_heard_slot: int | None = None,
    bump_mention: bool = True,
) -> dict[str, Any] | None:
    """Remember a caller on INTAKE (docs/03 §7 — remembered callers).

    Upserts ``callers[name]`` so a returning caller is recognised the moment a
    tip / request / shoutout with their name arrives. Bumps ``mention_count``,
    records their latest ``topic``, and — for a shoutout — sets ``shoutout_owed``
    so the Director's ``build_intent`` schedules the debt into a future talk slot.
    A blank/missing name is a no-op (anonymous callers aren't tracked). Returns
    the updated caller record, or None when there was no name to key on.

    Heuristic + deterministic — no LLM, so it's free to verify.
    """
    if not name or not str(name).strip():
        return None
    name = str(name).strip()

    state = read_state(conn)
    callers = state.setdefault("callers", {})
    rec = callers.get(name)
    if not isinstance(rec, dict):
        # tolerate a legacy bare/True marker — seed a fresh dict.
        rec = {"mention_count": 0}
    callers[name] = rec

    rec.setdefault("mention_count", 0)
    if bump_mention:
        rec["mention_count"] = int(rec.get("mention_count") or 0) + 1
    if topic:
        rec["topic"] = topic
    if shoutout_owed is not None:
        rec["shoutout_owed"] = bool(shoutout_owed)
    if last_heard_slot is not None:
        rec["last_heard_slot"] = last_heard_slot

    write_state(conn, state)
    return rec


def append_event(
    conn: sqlite3.Connection,
    kind: str,
    summary: str | None = None,
    slot_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO station_memory_events (kind, slot_id, summary, data) "
        "VALUES (?,?,?,?)",
        (kind, slot_id, summary, json.dumps(data or {}, ensure_ascii=False)),
    )
    return int(cur.lastrowid)


def recent_events(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, kind, slot_id, summary, data, created_at "
        "FROM station_memory_events ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["data"] = json.loads(d.get("data") or "{}")
        except json.JSONDecodeError:
            d["data"] = {}
        out.append(d)
    return out


def _active_running_bit(state: dict[str, Any]) -> dict[str, Any] | None:
    """The running bit the host is "carrying" right now: the one most recently
    used (largest ``last_used_slot``), else the first seeded bit. Just so the
    digest names ONE active texture rather than dumping the whole list."""
    bits = state.get("running_bits") or []
    bits = [b for b in bits if isinstance(b, dict) and b.get("description")]
    if not bits:
        return None
    used = [b for b in bits if b.get("last_used_slot") is not None]
    if used:
        return max(used, key=lambda b: b.get("last_used_slot") or -1)
    return bits[0]


def build_digest(conn: sqlite3.Connection) -> str:
    """A compact, prompt-shaped continuity digest for the writer (docs/03 §7).

    Surfaces — bounded/token-sane — exactly what lets the host sound like it
    remembers the night: the last few recent threads ("earlier tonight"), the
    callers it knows and which shoutouts it still owes, the active running bit
    (a recurring Glassfall texture), what's still pending on air, and the latest
    aired moments. Everything is read from the deterministic state + event log,
    so producing it costs nothing.
    """
    state = read_state(conn)
    events = recent_events(conn, limit=MAX_EVENTS_IN_DIGEST)
    lines: list[str] = []

    threads = state.get("recent_threads")
    if isinstance(threads, list) and threads:
        recent = [t for t in threads[-DIGEST_RECENT_THREADS:] if isinstance(t, dict)]
        if recent:
            lines.append(
                "Earlier tonight: "
                + " | ".join(t.get("summary", "") for t in recent if t.get("summary"))
            )

    callers = state.get("callers")
    if isinstance(callers, dict) and callers:
        owed: list[str] = []
        known: list[tuple[int, str]] = []
        for name, c in callers.items():
            if not isinstance(c, dict):
                known.append((0, name))
                continue
            label = name
            topic = c.get("topic")
            if topic:
                label = f"{name} ({topic})"
            if c.get("shoutout_owed"):
                owed.append(name)
            known.append((int(c.get("mention_count") or 0), label))
        # most-mentioned callers first, capped so the prompt stays bounded.
        known.sort(key=lambda kc: (-kc[0], kc[1]))
        top = [label for _, label in known[:DIGEST_KNOWN_CALLERS]]
        if top:
            lines.append("Known callers: " + ", ".join(top))
        if owed:
            lines.append(
                "Owed shoutouts (mention these by name, warmly): "
                + ", ".join(owed)
            )

    bit = _active_running_bit(state)
    if bit and bit.get("description"):
        lines.append("Running bit in play: " + str(bit["description"]))

    pending = state.get("pending")
    if isinstance(pending, dict):
        ptips = pending.get("tips") or []
        preqs = pending.get("requests") or []
        bits_pending = []
        if ptips:
            bits_pending.append(f"{len(ptips)} promised tip(s)")
        if preqs:
            bits_pending.append(f"{len(preqs)} promised request(s)")
        if bits_pending:
            lines.append("Still owed on air: " + ", ".join(bits_pending))

    if events:
        lines.append("Latest on-air moments:")
        for e in reversed(events):  # oldest of the recent first
            if e.get("summary"):
                lines.append(f"  - [{e['kind']}] {e['summary']}")

    return "\n".join(lines).strip()


def _load_json(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list)):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return None


def _first_speech_line(script: dict[str, Any]) -> str:
    """The first spoken line in a script timeline (heuristic recap fodder)."""
    timeline = script.get("timeline") if isinstance(script, dict) else None
    if not isinstance(timeline, list):
        return ""
    for item in timeline:
        if isinstance(item, dict) and item.get("kind") == "speech":
            text = (item.get("text") or "").strip()
            if text:
                return text
    return ""


def _clip(text: str, limit: int = 140) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _derive_recap(
    slot_id: int,
    show_type: str | None,
    script: dict[str, Any] | None,
    composition: dict[str, Any] | None,
    intent: dict[str, Any],
) -> str:
    """Derive a 1-line recap of what aired — HEURISTIC, no LLM (docs/03 §7).

    Per role, cheapest-good-signal first:
      * music slots  → the track title + dedication ("'Black Lake Waltz' for Ruth");
      * talk/news/etc → the script ``segment_title``, else its first speech line;
      * evergreen/bulletin/anything else → a short role label.
    Always returns a non-empty string so the recent-threads window stays useful.
    """
    title = ""
    if isinstance(script, dict):
        title = (script.get("segment_title") or "").strip()
        rs = script.get("render_summary")
        if isinstance(rs, dict) and rs.get("summary"):
            return _clip(str(rs["summary"]))
        if not title:
            title = (script.get("summary") or "").strip()

    if show_type == "music_block":
        track_title = ""
        if isinstance(composition, dict):
            track_title = composition.get("track_title") or ""
        dedication = (
            (intent.get("shoutout") if isinstance(intent, dict) else None)
            or (composition.get("dedication") if isinstance(composition, dict) else None)
        )
        track_title = track_title or title or "a song"
        if dedication:
            return _clip(f"Played “{track_title}” for {dedication}")
        return _clip(f"Played “{track_title}”")

    if title:
        return _clip(title)

    line = _first_speech_line(script or {})
    if line:
        return _clip(line)

    label = {
        "news": "The Midnight Bulletin",
        "weather": "the Fog Report",
        "commercial": "a Blue Spruce spot",
        "station_id": "a station ident",
    }.get(show_type or "", f"slot {slot_id}")
    return f"{label} aired"


def _bound_callers(conn: sqlite3.Connection, slot_id: int) -> list[tuple[str, str | None]]:
    """The ``(caller_name, topic)`` pairs of tips/requests bound to this slot.

    These are the callers the Director actually fed into the aired segment, so a
    returning caller's ``mention_count`` / ``last_heard_slot`` advance whenever
    their tip or dedication airs — purely from the durable join tables (no LLM).
    """
    out: list[tuple[str, str | None]] = []
    rows = conn.execute(
        "SELECT t.caller_name AS name, t.topic AS topic FROM tips t "
        "JOIN slot_tips st ON st.tip_id=t.id WHERE st.slot_id=?",
        (slot_id,),
    ).fetchall()
    for r in rows:
        if r["name"]:
            out.append((str(r["name"]).strip(), r["topic"]))
    rows = conn.execute(
        "SELECT COALESCE(sr.caller_name, sr.dedication) AS name, sr.description AS topic "
        "FROM song_requests sr JOIN slot_song_requests ss ON ss.song_request_id=sr.id "
        "WHERE ss.slot_id=?",
        (slot_id,),
    ).fetchall()
    for r in rows:
        if r["name"]:
            out.append((str(r["name"]).strip(), r["topic"]))
    return out


def post_air_hook(
    conn: sqlite3.Connection,
    slot: dict[str, Any],
) -> None:
    """Update memory after a segment airs (docs/03 §7 write path).

    Records an ``aired`` event with a heuristic 1-line recap, rolls the
    recent-threads window (``{summary, slot_index}``), marks any tips/song-requests
    bound to the slot as consumed, and — the continuity guarantee — settles the
    debts the Director surfaced into this slot's intent:

      * the callers actually fed into this segment (tips/requests bound to the
        slot, by ``caller_name``) get ``mention_count`` bumped and their
        ``last_heard_slot`` advanced — a returning caller is recognised next time;
      * callers whose owed shoutout this slot aired get ``shoutout_owed`` cleared
        (a promised shoutout can't silently evaporate);
      * a recurring bit used in this slot resets its ``last_used_slot`` so the bit
        lands again at a felt rhythm.

    All HEURISTIC + DETERMINISTIC (no LLM). Only happens AFTER air (never at plan
    time) so fallback-bridged or re-planned content never pollutes memory.
    """
    slot_id = slot["id"]
    script = _load_json(slot.get("script"))
    composition = _load_json(slot.get("composition_log"))
    intent = _load_json(slot.get("intent")) or {}
    slot_index = slot.get("seq")

    show_type = None
    show_id = slot.get("show_id")
    if show_id is not None:
        row = conn.execute(
            "SELECT type FROM shows WHERE id=?", (show_id,)
        ).fetchone()
        if row:
            show_type = row["type"]

    # Callers named in the rendered script's render_summary (best-effort).
    callers_in_script: list[str] = []
    if isinstance(script, dict):
        rs = script.get("render_summary")
        if isinstance(rs, dict):
            c = rs.get("callers")
            if isinstance(c, list):
                callers_in_script = [str(x).strip() for x in c if x]

    summary = _derive_recap(slot_id, show_type, script, composition, intent)
    append_event(conn, "aired", summary=summary, slot_id=slot_id)

    state = read_state(conn)
    callers = state.setdefault("callers", {})

    def _caller(name: str) -> dict[str, Any]:
        rec = callers.get(name)
        if not isinstance(rec, dict):
            rec = {"mention_count": 0} if rec in (None, True) else (
                rec if isinstance(rec, dict) else {"mention_count": 0}
            )
            callers[name] = rec
        rec.setdefault("mention_count", 0)
        return rec

    # --- callers actually fed into this segment (bound tips/requests) ----------
    # They were heard on air ⇒ bump mention_count + advance last_heard_slot.
    for name, topic in _bound_callers(conn, slot_id):
        if not name:
            continue
        rec = _caller(name)
        rec["mention_count"] = int(rec.get("mention_count") or 0) + 1
        rec["last_heard_slot"] = slot_index
        if topic and not rec.get("topic"):
            rec["topic"] = topic

    # --- settle owed shoutouts surfaced into this slot's intent (docs/03 §7) ---
    owed = intent.get("callbacks") if isinstance(intent, dict) else None
    aired_callers = set(callers_in_script)
    if isinstance(owed, list):
        aired_callers.update(str(x).strip() for x in owed if x)
    for name in aired_callers:
        if not name:
            continue
        rec = _caller(name)
        rec["shoutout_owed"] = False
        rec["last_heard_slot"] = slot_index

    # --- reset a recurring bit used in this slot (keep phase-3 behaviour) ------
    bit = intent.get("recurring_bit") if isinstance(intent, dict) else None
    if isinstance(bit, dict) and bit.get("id") is not None:
        bits = state.get("running_bits") or []
        for b in bits:
            if isinstance(b, dict) and b.get("id") == bit["id"]:
                b["last_used_slot"] = slot_index
                break

    # --- roll the recent-threads window ({summary, slot_index}) ---------------
    threads = state.setdefault("recent_threads", [])
    threads.append(
        {"summary": summary, "slot_index": slot_index, "slot_id": slot_id}
    )
    if len(threads) > MAX_THREAD_WINDOW:
        del threads[:-MAX_THREAD_WINDOW]
    write_state(conn, state)

    # Mark tips/requests bound to this slot.
    conn.execute(
        "UPDATE tips SET status='used', used_in_slot_id=? "
        "WHERE id IN (SELECT tip_id FROM slot_tips WHERE slot_id=?) AND status!='used'",
        (slot_id, slot_id),
    )
    conn.execute(
        "UPDATE song_requests SET status='aired', used_in_slot_id=? "
        "WHERE id IN (SELECT song_request_id FROM slot_song_requests WHERE slot_id=?) "
        "AND status!='aired'",
        (slot_id, slot_id),
    )
