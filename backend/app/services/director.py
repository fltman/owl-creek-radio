"""Program Director — free-running clock-wheel planner (docs/03).

The Director is a perpetual loop that never asks "what time is it?" — it asks
"how many slots have I emitted (``slot_index`` = number of slot rows), and what
does the rhythm say comes next?" Time is replaced by a monotonic slot count;
cadence is expressed as *every-N-slots* / *ratios* (docs/03 §2). Ordering is by
``schedule_slots.seq`` (REAL) only — never a wall clock.

This builds the FULL docs/03 design ON TOP of the phase-2 wheel:

  * §1 CLOCK WHEEL — a fixed 12-position template walked by ``slot_index mod 12``;
    each position resolves to a concrete enabled show by *weighted eligibility*
    (``is_due AND spacing_ok``) and DEGRADES along a role chain toward MUSIC, so
    ``plan_next_slot`` can ALWAYS append something.
  * §2 CADENCE — the free-form ``shows.cadence`` strings are parsed into three
    kinds: ``EVERY_N_SLOTS(n)``, ``EVERY_N_OF_ROLE(n, role)``, ``RATIO(target)``.
    ``is_due`` gates furniture (news/weather/station_id/commercial) so a position
    only fires when its show is actually due — else it degrades to music.
  * §2 SPACING GUARDS — anti-clumping: never two TALK back-to-back, ≥N music
    between talk breaks, a minimum gap between ad stopsets, news/weather never
    adjacent to each other or a stopset.
  * §7 build_intent — when planning a TALK slot, surface station_memory callbacks
    (owed shoutouts, a due recurring bit, recent threads) + assigned tips into the
    slot intent so the renderer can do callbacks.

**Restart safety:** every counter (``slot_index``, ``since_last[show]``,
``role_count[role]``, ``music_streak``, ``since_last_ad``, ``last_role``) is
DERIVED from the ``schedule_slots`` table — the durable source of truth — so the
Director resumes its rhythm exactly after a process restart with no extra state
to keep in sync. The ``Context`` is computed once per planning call and advanced
in-memory as slots are appended, so a long horizon plans correctly and cheaply.

The wheel/cadence/injection logic is DETERMINISTIC Python — no LLM call — so it
is fully unit-testable at zero API spend.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Optional

from ..config import settings
from . import memory

# ---------------------------------------------------------------------------
# docs/03 §1 — the 12-position clock wheel.
# ---------------------------------------------------------------------------
WHEEL: list[str] = [
    "STATION_ID",  # 0  short ident at the top of the wheel
    "MUSIC",       # 1
    "MUSIC",       # 2
    "TALK",        # 3  host segment (reads tips / banter)
    "MUSIC",       # 4
    "NEWS",        # 5  only when news cadence is due (else FLEX→MUSIC)
    "MUSIC",       # 6
    "COMMERCIAL",  # 7  stopset
    "MUSIC",       # 8
    "TALK",        # 9
    "MUSIC",       # 10
    "WEATHER",     # 11 only when weather cadence is due (else FLEX→MUSIC)
]

# Graceful degradation chains toward MUSIC (always available — the library
# guarantees a track, so MUSIC never fails). Terminates at music_block.
DEGRADE_CHAIN: dict[str, list[str]] = {
    "STATION_ID": ["STATION_ID", "TALK", "MUSIC"],
    "NEWS": ["NEWS", "TALK", "MUSIC"],
    "WEATHER": ["WEATHER", "TALK", "MUSIC"],
    "COMMERCIAL": ["COMMERCIAL", "MUSIC"],
    "TALK": ["TALK", "MUSIC"],
    "MUSIC": ["MUSIC", "TALK"],
    "FLEX": ["MUSIC", "TALK"],
}

ROLE_TO_TYPES: dict[str, list[str]] = {
    "STATION_ID": ["station_id"],
    "NEWS": ["news"],
    "WEATHER": ["weather"],
    "COMMERCIAL": ["commercial"],
    "TALK": ["talk"],
    "MUSIC": ["music_block"],
}

# Map a stored show type back to a wheel role (so we can read the tail's rhythm).
TYPE_TO_ROLE: dict[str, str] = {
    "station_id": "STATION_ID",
    "news": "NEWS",
    "weather": "WEATHER",
    "commercial": "COMMERCIAL",
    "talk": "TALK",
    "music_block": "MUSIC",
}

ALL_ROLES = ("STATION_ID", "NEWS", "WEATHER", "COMMERCIAL", "TALK", "MUSIC")

# ---------------------------------------------------------------------------
# docs/03 §2 — anti-clumping spacing rules (a felt rhythm without a clock).
# ---------------------------------------------------------------------------
MAX_CONSECUTIVE_TALK = 1
MIN_MUSIC_BETWEEN_TALK = 2
MIN_SLOTS_BETWEEN_ADS = 6
NEWS_WEATHER_NOT_ADJACENT = True
# Spoken segments must never butt up against one another — there is always a song
# (or at least an ident/jingle) between them, or the hand-off feels abrupt. MUSIC
# (a song) and STATION_ID (a jingle/ident) are the bridges; these four are the
# spoken roles that may not be adjacent to each other.
SPOKEN_ROLES = ("NEWS", "WEATHER", "COMMERCIAL", "TALK")

# docs/03 §4 — injection knobs.
TIP_SOFT_CAP = 3          # > this many tips on one talk slot ⇒ try to wake an extra talk break
GEN_LEAD_SLOTS = 3        # reserve a music slot ~this many ahead for an un-matched request
INTENT_RECENT_THREADS = 3  # how many recent threads to surface for callbacks


# ===========================================================================
# Cadence parsing (docs/03 §2)
# ===========================================================================


@dataclass(frozen=True)
class Cadence:
    """A parsed cadence rule. ``kind`` ∈ {every_n_slots, every_n_of_role, ratio}."""

    kind: str
    n: int = 0
    role: Optional[str] = None
    target: float = 0.0


# Sensible defaults mapping the seeded free-form strings → concrete cadences.
# The wheel is 12 slots, so "once per lap" ≈ EVERY_N_SLOTS(12).
def parse_cadence(raw: Optional[str], show_type: str) -> Cadence:
    """Parse a free-form ``shows.cadence`` hint into a typed :class:`Cadence`.

    Mapping (docs/03 §2), tuned to a 12-slot wheel:

      * ``every_N_slots``  → ``EVERY_N_SLOTS(N)``
      * ``every_N_songs``  → ``EVERY_N_OF_ROLE(N, MUSIC)``  (e.g. a music block
        that wants to recur every 3rd music slot)
      * ``hourly``         → ``EVERY_N_SLOTS(12)`` (about once per wheel lap)
      * ``anchor``         → ``RATIO(0.20)`` — the talk anchor keeps a steady
        share of airtime; the wheel + ratio quota self-correct around it
      * ``rare``           → ``EVERY_N_SLOTS(24)`` (sparse — twice a lap apart)
      * unknown/empty      → a type-appropriate default

    Unknown strings fall back to a per-type default so a mis-typed cadence never
    breaks planning.
    """
    s = (raw or "").strip().lower()

    # every_<n>_slots  /  every_<n>_songs|tracks|music
    if s.startswith("every_"):
        parts = s.split("_")
        if len(parts) >= 3 and parts[1].isdigit():
            n = max(1, int(parts[1]))
            unit = parts[2]
            if unit in ("slot", "slots"):
                return Cadence("every_n_slots", n=n)
            if unit in ("song", "songs", "track", "tracks", "music"):
                return Cadence("every_n_of_role", n=n, role="MUSIC")
            # every_N_<otherrole> → EVERY_N_OF_ROLE on that role if recognized
            role = {
                "news": "NEWS", "weather": "WEATHER", "ad": "COMMERCIAL",
                "ads": "COMMERCIAL", "commercial": "COMMERCIAL",
                "talk": "TALK", "id": "STATION_ID", "ident": "STATION_ID",
            }.get(unit)
            if role:
                return Cadence("every_n_of_role", n=n, role=role)
            return Cadence("every_n_slots", n=n)

    if s == "hourly":
        return Cadence("every_n_slots", n=12)
    if s == "anchor":
        # The talk anchor: keep ~20% of slots as talk via a ratio quota.
        return Cadence("ratio", target=0.20)
    if s == "rare":
        return Cadence("every_n_slots", n=24)

    # Type-appropriate defaults for anything unrecognized.
    defaults = {
        "news": Cadence("every_n_slots", n=12),
        "weather": Cadence("every_n_slots", n=6),
        "commercial": Cadence("every_n_of_role", n=4, role="MUSIC"),
        "station_id": Cadence("every_n_slots", n=12),
        "talk": Cadence("ratio", target=0.20),
        "music_block": Cadence("ratio", target=0.60),
    }
    return defaults.get(show_type, Cadence("every_n_slots", n=6))


# ===========================================================================
# Planning Context — every counter DERIVED from schedule_slots (restart-safe)
# ===========================================================================


@dataclass
class Context:
    """In-memory snapshot of the free-running counters (docs/03 §2 COUNTERS).

    Built once from ``schedule_slots`` (the durable truth) and advanced in place
    as ``plan_next_slot`` appends, so a multi-slot plan computes correctly and
    cheaply without re-querying per slot. After a restart the same counters are
    re-derived from the persisted slots, so the rhythm resumes seamlessly.
    """

    slot_index: int = 0                                 # total slots ever emitted
    since_last: dict[int, int] = field(default_factory=dict)   # show_id → slots since aired/planned
    role_count: dict[str, int] = field(default_factory=dict)   # role → count emitted
    role_since_last_show: dict[int, dict[str, int]] = field(default_factory=dict)
    # ^ show_id → {role → count of that role since this show last appeared} (EVERY_N_OF_ROLE)
    music_streak: int = 0                               # consecutive MUSIC at the tail
    since_last_ad: int = 10_000                         # slots since the last COMMERCIAL
    last_role: Optional[str] = None
    recent_roles: list[str] = field(default_factory=list)   # tail roles, newest LAST
    tail_seq: float = -1.0                              # MAX(seq); next append is tail_seq+1
    # Arc-of-the-night pacing leans. Defaults = the neutral module constants, so a
    # Context built WITHOUT a night phase behaves exactly as before (all existing
    # tests unchanged). build_context(phase=...) overrides them for production.
    min_music_between_talk: int = MIN_MUSIC_BETWEEN_TALK
    min_slots_between_ads: int = MIN_SLOTS_BETWEEN_ADS
    allow_ads: bool = True
    talk_ratio: Optional[float] = None   # None → use the show's parsed cadence ratio
    music_ratio: Optional[float] = None


def _slot_role(intent_raw: Any, show_type: Optional[str]) -> Optional[str]:
    """The resolved wheel role for a slot — its stored intent ``wheel_role`` if
    present (the role actually used after spacing/degrade), else mapped from the
    show type."""
    if isinstance(intent_raw, str) and intent_raw:
        try:
            r = (json.loads(intent_raw) or {}).get("wheel_role")
            if r:
                return r
        except json.JSONDecodeError:
            pass
    if show_type:
        return TYPE_TO_ROLE.get(show_type)
    return None


def build_context(
    conn: sqlite3.Connection,
    shows: list[dict[str, Any]],
    phase: Any = None,
) -> Context:
    """Derive the full counter Context from ``schedule_slots`` (restart-safe).

    Walks every slot in seq order ONCE, computing slot_index, per-role counts,
    per-show ``since_last``, the music streak, ad spacing, and the per-show
    "role count since this show last appeared" used by EVERY_N_OF_ROLE cadence.

    ``phase`` (a ``night_phase.NightPhase``) overlays the arc-of-the-night pacing
    leans (longer music runs, fewer/no ads, sparser talk in the dead hours). When
    omitted the Context keeps the neutral module-constant behaviour.
    """
    ctx = Context()
    show_ids = [int(s["id"]) for s in shows]
    ctx.since_last = {sid: 10_000 for sid in show_ids}
    ctx.role_count = {r: 0 for r in ALL_ROLES}
    ctx.role_since_last_show = {sid: {r: 0 for r in ALL_ROLES} for sid in show_ids}

    rows = conn.execute(
        "SELECT s.seq AS seq, s.show_id AS show_id, s.intent AS intent, "
        "sh.type AS type FROM schedule_slots s "
        "LEFT JOIN shows sh ON sh.id=s.show_id ORDER BY s.seq"
    ).fetchall()

    roles_in_order: list[str] = []
    for r in rows:
        ctx.slot_index += 1
        ctx.tail_seq = float(r["seq"])
        role = _slot_role(r["intent"], r["type"]) or "MUSIC"
        roles_in_order.append(role)

        # role_count for ratios
        ctx.role_count[role] = ctx.role_count.get(role, 0) + 1

        # per-show "role count since this show last appeared" — bump every show's
        # counter for this role, then zero the show that just appeared.
        for sid in show_ids:
            ctx.role_since_last_show[sid][role] = (
                ctx.role_since_last_show[sid].get(role, 0) + 1
            )
        sid_here = r["show_id"]
        if sid_here is not None and int(sid_here) in ctx.role_since_last_show:
            for rr in ALL_ROLES:
                ctx.role_since_last_show[int(sid_here)][rr] = 0

        # since_last[show] — bump all, zero the one that just appeared.
        for sid in show_ids:
            ctx.since_last[sid] = ctx.since_last.get(sid, 10_000) + 1
        if sid_here is not None and int(sid_here) in ctx.since_last:
            ctx.since_last[int(sid_here)] = 0

        # music streak + ad spacing + last role
        ctx.music_streak = ctx.music_streak + 1 if role == "MUSIC" else 0
        ctx.since_last_ad = 0 if role == "COMMERCIAL" else ctx.since_last_ad + 1
        ctx.last_role = role

    ctx.recent_roles = roles_in_order[-8:]

    if phase is not None:
        ctx.min_music_between_talk = phase.min_music_between_talk
        ctx.min_slots_between_ads = phase.min_slots_between_ads
        ctx.allow_ads = phase.allow_ads
        ctx.talk_ratio = phase.talk_ratio
        ctx.music_ratio = phase.music_ratio

    return ctx


def _advance_context(ctx: Context, show: dict[str, Any], role: str) -> None:
    """Mutate the Context as if ``show`` aired into a ``role`` slot (docs/03 §3)."""
    ctx.slot_index += 1
    ctx.role_count[role] = ctx.role_count.get(role, 0) + 1
    for sid in list(ctx.since_last.keys()):
        ctx.since_last[sid] += 1
    sid = int(show["id"])
    if sid in ctx.since_last:
        ctx.since_last[sid] = 0
    for s2 in ctx.role_since_last_show.values():
        s2[role] = s2.get(role, 0) + 1
    if sid in ctx.role_since_last_show:
        for rr in ALL_ROLES:
            ctx.role_since_last_show[sid][rr] = 0
    ctx.music_streak = ctx.music_streak + 1 if role == "MUSIC" else 0
    ctx.since_last_ad = 0 if role == "COMMERCIAL" else ctx.since_last_ad + 1
    ctx.last_role = role
    ctx.recent_roles = (ctx.recent_roles + [role])[-8:]
    ctx.tail_seq += 1.0


# ===========================================================================
# is_due + spacing (docs/03 §2)
# ===========================================================================


def is_due(show: dict[str, Any], ctx: Context) -> bool:
    """Cadence gate (docs/03 §2 ``is_due``) for furniture/anchor shows.

    A MUSIC show with no specific cadence is always due (the wheel's music
    positions should never be starved). Other roles fire only when their parsed
    cadence says so, so a furniture position degrades to music when not due.
    """
    cad = parse_cadence(show.get("cadence"), show.get("type", ""))
    sid = int(show["id"])
    if cad.kind == "every_n_slots":
        return ctx.since_last.get(sid, 10_000) >= cad.n
    if cad.kind == "every_n_of_role":
        role = cad.role or "MUSIC"
        return ctx.role_since_last_show.get(sid, {}).get(role, 10_000) >= cad.n
    if cad.kind == "ratio":
        role = TYPE_TO_ROLE.get(show.get("type", ""), "MUSIC")
        # Arc-of-the-night: bend the talk/music share by phase when set (sparser
        # talk + more music late), else the show's own parsed ratio target.
        target = cad.target
        if role == "TALK" and ctx.talk_ratio is not None:
            target = ctx.talk_ratio
        elif role == "MUSIC" and ctx.music_ratio is not None:
            target = ctx.music_ratio
        current = ctx.role_count.get(role, 0) / max(1, ctx.slot_index)
        return current < target  # under quota → eligible
    return True


def spacing_ok(role: str, ctx: Context) -> bool:
    """Anti-clumping guard (docs/03 §2 ``spacing_ok``).

    MUSIC and STATION_ID are unconstrained, which is what lets the degrade chain
    always terminate at a real slot.
    """
    recent = ctx.recent_roles
    # No two spoken segments back-to-back: a song or ident must bridge them.
    if role in SPOKEN_ROLES and ctx.last_role in SPOKEN_ROLES:
        return False
    if role == "TALK":
        # never two talk back-to-back (MAX_CONSECUTIVE_TALK = 1) …
        if ctx.last_role == "TALK":
            return False
        # … and keep ≥ MIN_MUSIC_BETWEEN_TALK music since the last talk.
        music_since_talk = 0
        for prev in reversed(recent):
            if prev == "TALK":
                break
            if prev == "MUSIC":
                music_since_talk += 1
        if "TALK" in recent and music_since_talk < ctx.min_music_between_talk:
            return False
    if role == "COMMERCIAL":
        # The dead hours drop ad stopsets entirely (allow_ads=False → spacing
        # floor is effectively infinite); otherwise honour the phase's floor.
        if not ctx.allow_ads:
            return False
        if ctx.since_last_ad < ctx.min_slots_between_ads:
            return False
    if role in ("NEWS", "WEATHER") and NEWS_WEATHER_NOT_ADJACENT:
        if ctx.last_role in ("NEWS", "WEATHER", "COMMERCIAL"):
            return False
    return True


# ===========================================================================
# Show selection (docs/03 §3)
# ===========================================================================


def _enabled_shows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM shows WHERE enabled=1 ORDER BY id").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["data_sources_list"] = json.loads(d.get("data_sources") or "[]")
        except json.JSONDecodeError:
            d["data_sources_list"] = []
        out.append(d)
    return out


def _shows_for_role(shows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    types = ROLE_TO_TYPES.get(role, [])
    return [s for s in shows if s["type"] in types]


def _weighted_pick(candidates: list[dict[str, Any]], ctx: Context) -> dict[str, Any]:
    """Pick among eligible shows. Deterministic: prefer the one most "overdue"
    (largest ``since_last``), tie-broken by id, so the same inputs always yield
    the same plan (testable, no RANDOM in the wheel)."""
    return max(candidates, key=lambda s: (ctx.since_last.get(int(s["id"]), 0), -int(s["id"])))


def resolve_show(
    shows: list[dict[str, Any]], role: str, ctx: Context
) -> tuple[Optional[dict[str, Any]], str]:
    """Resolve one wheel position to a concrete show (docs/03 §3 ``resolve_show``).

    A candidate role is accepted only when it has an enabled, *due* show that
    also passes spacing. Otherwise we DEGRADE along the role's chain toward
    MUSIC. The terminal fallback is any music show (then any enabled show), so
    this never returns ``(None, …)`` while at least one show is enabled.
    Returns ``(show, resolved_role)``.
    """
    for fb_role in DEGRADE_CHAIN.get(role, [role]):
        candidates = _shows_for_role(shows, fb_role)
        if not candidates or not spacing_ok(fb_role, ctx):
            continue
        eligible = [s for s in candidates if is_due(s, ctx)]
        if eligible:
            return _weighted_pick(eligible, ctx), fb_role
        # MUSIC has no hard cadence gate — if it passed spacing, take it even
        # when is_due() is "under quota false", so music never starves the wheel.
        if fb_role == "MUSIC":
            return _weighted_pick(candidates, ctx), "MUSIC"
    # Terminal fallbacks (never fail): any music show, then any show at all.
    music = _shows_for_role(shows, "MUSIC")
    if music:
        return _weighted_pick(music, ctx), "MUSIC"
    return (shows[0] if shows else None), role


# ===========================================================================
# build_intent — station_memory read-path callbacks (docs/03 §7)
# ===========================================================================


def _pending_tip_ids(conn: sqlite3.Connection, limit: int = 3) -> list[int]:
    """Up to ``limit`` fresh pending tips not yet bound to any slot."""
    rows = conn.execute(
        "SELECT id FROM tips WHERE status='pending' "
        "AND id NOT IN (SELECT tip_id FROM slot_tips) ORDER BY id LIMIT ?",
        (limit,),
    ).fetchall()
    return [int(r["id"]) for r in rows]


def build_intent(
    conn: sqlite3.Connection,
    show: dict[str, Any],
    wheel_position: str,
    resolved_role: str,
    ctx: Context,
) -> dict[str, Any]:
    """Assemble the slot intent (docs/03 §7 read path).

    For TALK slots we surface continuity callbacks from ``station_memory`` so the
    renderer's prompt can do them: owed shoutouts, a due recurring bit, and the
    last few recent threads — same clockless slot-count vocabulary as everything
    else (a bit is "due" when ``slot_index - last_used_slot >= recurrence_target``).
    """
    intent: dict[str, Any] = {
        "wheel_role": resolved_role,
        "wheel_position": wheel_position,
        "show_type": show["type"],
        "slot_index": ctx.slot_index,
    }
    data_sources = show.get("data_sources_list") or []

    if resolved_role == "TALK":
        if "hotline_tips" in data_sources:
            tip_ids = _pending_tip_ids(conn)
            if tip_ids:
                intent["tip_ids"] = tip_ids

        mem = memory.read_state(conn)
        # Owed shoutouts — callers with shoutout_owed.
        callers = mem.get("callers") or {}
        owed = []
        if isinstance(callers, dict):
            for name, c in callers.items():
                if isinstance(c, dict) and c.get("shoutout_owed"):
                    owed.append(name)
                elif c is True:  # tolerate a bare set-like marker
                    owed.append(name)
        if owed:
            intent["callbacks"] = owed

        # A due recurring bit (recurrence as a slot-count cadence).
        bits = mem.get("running_bits") or []
        if isinstance(bits, list):
            for bit in bits:
                if not isinstance(bit, dict):
                    continue
                last = bit.get("last_used_slot")
                target = bit.get("recurrence_target")
                if target is None:
                    continue
                last = -10_000 if last is None else last
                if ctx.slot_index - last >= target:
                    intent["recurring_bit"] = {
                        "id": bit.get("id"),
                        "description": bit.get("description"),
                    }
                    break

        # Recent threads so the host can reference "earlier tonight".
        threads = mem.get("recent_threads") or []
        if isinstance(threads, list) and threads:
            intent["recent_threads"] = [
                t.get("summary") for t in threads[-INTENT_RECENT_THREADS:]
                if isinstance(t, dict) and t.get("summary")
            ]

    return intent


# ===========================================================================
# Core selection loop — plan_next_slot / plan (docs/03 §3)
# ===========================================================================


def _bind_tips(conn: sqlite3.Connection, slot_id: int, tip_ids: list[int]) -> None:
    for tid in tip_ids:
        conn.execute(
            "INSERT OR IGNORE INTO slot_tips (slot_id, tip_id) VALUES (?,?)",
            (slot_id, tid),
        )


def plan_next_slot(
    conn: sqlite3.Connection,
    shows: list[dict[str, Any]],
    ctx: Optional[Context] = None,
) -> Optional[dict[str, Any]]:
    """Append one ``planned`` slot at the tail (docs/03 §3 ``plan_next_slot``).

    Resolves the wheel position for the current ``slot_index`` into a concrete
    show, builds its intent (with memory callbacks for talk slots), inserts the
    slot, binds any assigned tips, and advances the in-memory counters. Returns
    the new slot dict (or None if there are no enabled shows).

    ``ctx`` may be passed to plan many slots in one batch without rebuilding the
    counters each time; if omitted it is derived from the DB.
    """
    if not shows:
        return None
    if ctx is None:
        ctx = build_context(conn, shows)

    wheel_position = WHEEL[ctx.slot_index % len(WHEEL)]
    show, resolved_role = resolve_show(shows, wheel_position, ctx)
    if show is None:
        return None

    intent = build_intent(conn, show, wheel_position, resolved_role, ctx)
    seq = ctx.tail_seq + 1.0
    cur = conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status) "
        "VALUES (?,?,?,'planned')",
        (seq, show["id"], json.dumps(intent, ensure_ascii=False)),
    )
    slot_id = int(cur.lastrowid)

    tip_ids = intent.get("tip_ids") or []
    if tip_ids:
        _bind_tips(conn, slot_id, tip_ids)

    _advance_context(ctx, show, resolved_role)

    row = conn.execute("SELECT * FROM schedule_slots WHERE id=?", (slot_id,)).fetchone()
    return dict(row)


def _planned_count(conn: sqlite3.Connection) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM schedule_slots WHERE status='planned'"
    ).fetchone()
    return int(row["c"]) if row else 0


def plan(
    conn: sqlite3.Connection,
    count: Optional[int] = None,
    phase: Any = None,
) -> tuple[int, list[dict[str, Any]]]:
    """Append planned slots (docs/03 §5 reconcile-A).

    If ``count`` is given, append exactly that many. Otherwise top up to
    ``SCHEDULE_PLAN_AHEAD`` planned slots at the tail (so injection always has
    fresh ``PLANNED && !locked`` slots to mutate). Returns (appended, slots).

    A single ``Context`` is built up front and advanced in-memory across the
    whole batch, so the rhythm is consistent and we don't re-scan per slot.
    ``phase`` (arc-of-the-night) bends the batch's pacing — passed by the
    production callers (the worker top-up + the /director/plan route); omitted in
    tests so the rhythm stays deterministic.
    """
    shows = _enabled_shows(conn)
    if not shows:
        return 0, []
    ctx = build_context(conn, shows, phase=phase)
    appended: list[dict[str, Any]] = []

    if count is not None:
        for _ in range(max(0, count)):
            s = plan_next_slot(conn, shows, ctx)
            if s:
                appended.append(s)
        return len(appended), appended

    target = settings.SCHEDULE_PLAN_AHEAD
    guard = 0
    while _planned_count(conn) < target and guard < target * 4:
        s = plan_next_slot(conn, shows, ctx)
        guard += 1
        if not s:
            break
        appended.append(s)
    return len(appended), appended


def planned_total(conn: sqlite3.Connection) -> int:
    return _planned_count(conn)


# ===========================================================================
# Injection (docs/03 §4) — fresh tips / song requests into the nearest
# PLANNED && !locked slot of the right role. A slot is "locked" the moment it
# leaves 'planned' (rendering/ready/aired), so injection never races the renderer.
# ===========================================================================


def _intent_of(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    raw = row["intent"] if isinstance(row, sqlite3.Row) else row.get("intent")
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw:
        try:
            return json.loads(raw) or {}
        except json.JSONDecodeError:
            return {}
    return {}


def _write_intent(conn: sqlite3.Connection, slot_id: int, intent: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE schedule_slots SET intent=? WHERE id=?",
        (json.dumps(intent, ensure_ascii=False), slot_id),
    )


def _first_planned_slot_for_role(
    conn: sqlite3.Connection, role: str, *, require_data_source: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Nearest (lowest-seq) PLANNED && !locked slot whose resolved role matches.

    'locked' = status left 'planned', so we only ever select ``status='planned'``.
    When ``require_data_source`` is given, the slot's show must allow it
    (e.g. ``hotline_tips`` / ``song_requests``).
    """
    rows = conn.execute(
        "SELECT s.*, sh.type AS show_type, sh.data_sources AS data_sources "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status='planned' ORDER BY s.seq",
    ).fetchall()
    for r in rows:
        d = dict(r)
        slot_role = _slot_role(d.get("intent"), d.get("show_type"))
        if slot_role != role:
            continue
        if require_data_source is not None:
            try:
                ds = json.loads(d.get("data_sources") or "[]")
            except json.JSONDecodeError:
                ds = []
            if require_data_source not in ds:
                continue
        return d
    return None


def _nth_planned_music_slot(
    conn: sqlite3.Connection, offset: int, *, require_data_source: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """The ``offset``-th (0-based) PLANNED music slot allowing the data source.

    Used to RESERVE a slot a few ahead for an un-matched song request whose
    generation is async (we don't block a near slot). Falls back to the last
    available planned music slot if fewer than ``offset+1`` exist.
    """
    rows = conn.execute(
        "SELECT s.*, sh.type AS show_type, sh.data_sources AS data_sources "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status='planned' ORDER BY s.seq",
    ).fetchall()
    music_slots: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        if _slot_role(d.get("intent"), d.get("show_type")) != "MUSIC":
            continue
        if require_data_source is not None:
            try:
                ds = json.loads(d.get("data_sources") or "[]")
            except json.JSONDecodeError:
                ds = []
            if require_data_source not in ds:
                continue
        music_slots.append(d)
    if not music_slots:
        return None
    return music_slots[min(offset, len(music_slots) - 1)]


def _promote_to_talk(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Phones-light-up: try to wake an extra talk break (docs/03 §4 ``TIP_SOFT_CAP``).

    Promote the nearest PLANNED && !locked MUSIC/FLEX slot whose show allows
    hotline_tips to a TALK intent — but only if spacing allows a talk there, so
    we never violate the anti-clumping rules. Returns the promoted slot or None.
    """
    shows = _enabled_shows(conn)
    talk_shows = _shows_for_role(shows, "TALK")
    talk_shows = [s for s in talk_shows if "hotline_tips" in (s.get("data_sources_list") or [])]
    if not talk_shows:
        return None

    rows = conn.execute(
        "SELECT s.*, sh.type AS show_type FROM schedule_slots s "
        "LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status='planned' ORDER BY s.seq",
    ).fetchall()
    # Build a role list up to each candidate to check spacing locally.
    seq_roles: list[tuple[float, str, dict[str, Any]]] = []
    for r in rows:
        d = dict(r)
        role = _slot_role(d.get("intent"), d.get("show_type")) or "MUSIC"
        seq_roles.append((float(d["seq"]), role, d))

    for i, (_seq, role, d) in enumerate(seq_roles):
        if role not in ("MUSIC", "FLEX"):
            continue
        # local spacing: previous role must not be TALK and ≥ MIN music since talk
        prev_roles = [seq_roles[j][1] for j in range(i)]
        if prev_roles and prev_roles[-1] == "TALK":
            continue
        music_since_talk = 0
        ok = True
        for pr in reversed(prev_roles):
            if pr == "TALK":
                break
            if pr == "MUSIC":
                music_since_talk += 1
        if "TALK" in prev_roles and music_since_talk < MIN_MUSIC_BETWEEN_TALK:
            ok = False
        # also next slot mustn't already be TALK (avoid back-to-back forward)
        if i + 1 < len(seq_roles) and seq_roles[i + 1][1] == "TALK":
            ok = False
        if not ok:
            continue

        show = _weighted_pick(talk_shows, build_context(conn, shows))
        intent = _intent_of(d)
        intent["wheel_role"] = "TALK"
        intent["show_type"] = show["type"]
        intent["promoted_for_tips"] = True
        conn.execute(
            "UPDATE schedule_slots SET show_id=?, intent=? WHERE id=? AND status='planned'",
            (show["id"], json.dumps(intent, ensure_ascii=False), d["id"]),
        )
        return dict(
            conn.execute("SELECT * FROM schedule_slots WHERE id=?", (d["id"],)).fetchone()
        )
    return None


# ===========================================================================
# Priority front-injection — hotline tips/shoutouts/requests jump the queue
# ===========================================================================
# The render buffer can be deep (many minutes of already-rendered slots), so the
# nearest PLANNED slot is far out. A hotline tip/shoutout/request should air SOON.
# We insert a dedicated slot at a fractional ``seq`` just ahead of the playhead:
# the worker renders the lowest-seq PLANNED slot first (so it's prepared next) and
# ``playout._lowest_ready`` airs the lowest-seq READY slot (so it airs next once
# ready) — minutes away instead of the whole buffer depth. The live buffer keeps
# playing meanwhile, so there's no gap.


def _current_seq(conn: sqlite3.Connection) -> Optional[float]:
    row = conn.execute("SELECT current_seq FROM playout_state WHERE id=1").fetchone()
    if not row or row["current_seq"] is None:
        return None
    return float(row["current_seq"])


def _front_seq(conn: sqlite3.Connection) -> float:
    """A fractional seq strictly between the playhead and the next scheduled slot,
    so a slot inserted here airs next (once rendered)."""
    cur = _current_seq(conn)
    if cur is None:
        row = conn.execute(
            "SELECT MIN(seq) AS s FROM schedule_slots WHERE status!='aired'"
        ).fetchone()
        base = float(row["s"]) if row and row["s"] is not None else 1.0
        return base - 0.5
    row = conn.execute(
        "SELECT MIN(seq) AS s FROM schedule_slots WHERE seq > ?", (cur,)
    ).fetchone()
    nxt = float(row["s"]) if row and row["s"] is not None else cur + 1.0
    return (cur + nxt) / 2.0


def _front_create_slot(
    conn: sqlite3.Connection,
    role: str,
    require_data_source: str,
    base_intent: dict[str, Any],
) -> Optional[int]:
    """Insert a PLANNED priority slot at the front of the queue for a hotline item.

    Picks an enabled show of ``role`` that allows ``require_data_source``, stamps
    the intent ``priority``/``hotline`` (so the renderer/UI know it jumped the
    queue), and places it at ``_front_seq``. Returns the new slot id, or None when
    no eligible show exists.
    """
    shows = _enabled_shows(conn)
    cands = _shows_for_role(shows, role)
    cands = [s for s in cands if require_data_source in (s.get("data_sources_list") or [])]
    if not cands:
        return None
    show = _weighted_pick(cands, build_context(conn, shows))
    intent = dict(base_intent)
    intent.update(
        {"wheel_role": role, "show_type": show["type"], "priority": True, "hotline": True}
    )
    cur = conn.execute(
        "INSERT INTO schedule_slots (seq, show_id, intent, status) VALUES (?,?,?,'planned')",
        (_front_seq(conn), show["id"], json.dumps(intent, ensure_ascii=False)),
    )
    return int(cur.lastrowid)


def _open_priority_talk_slot(conn: sqlite3.Connection) -> Optional[int]:
    """An existing front PLANNED priority talk slot with room for another tip (so a
    flurry of calls batches onto one break instead of spawning a talk slot each)."""
    cur = _current_seq(conn)
    cur = cur if cur is not None else -1.0e18
    rows = conn.execute(
        "SELECT s.*, sh.type AS show_type FROM schedule_slots s "
        "LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status='planned' AND s.seq > ? ORDER BY s.seq",
        (cur,),
    ).fetchall()
    for r in rows:
        d = dict(r)
        intent = _intent_of(d)
        if not intent.get("priority"):
            continue
        role = intent.get("wheel_role") or _slot_role(d.get("intent"), d.get("show_type"))
        if role != "TALK":
            continue
        # Batch all hotline tips onto the one front break (the renderer reads only
        # a couple per segment) rather than spawning back-to-back talk slots.
        return int(d["id"])
    return None


def inject_tip(conn: sqlite3.Connection, tip_id: int) -> Optional[int]:
    """Front-inject a hotline tip/shoutout so it airs SOON (docs/03 §4, priority).

    Remembers the caller (returning-caller recognition + owed-shoutout debt), then
    batches the tip onto an open front priority talk slot, or creates a dedicated
    talk slot just ahead of the playhead (rendered next, aired within a slot or
    two — not at the far end of the buffer). Records the ``slot_tips`` join so the
    renderer weaves it and the post-air hook marks it used. Returns the slot id, or
    None when no talk show accepts hotline tips.
    """
    row = conn.execute(
        "SELECT id, topic, caller_name FROM tips WHERE id=?", (tip_id,)
    ).fetchone()
    if not row:
        return None

    # Remember the caller on intake (docs/03 §7) so a returning caller is
    # recognised and an owed-shoutout topic is tracked. A 'shoutout' tip (topic)
    # sets the debt the Director surfaces into a future talk slot via build_intent.
    if row["caller_name"]:
        topic = row["topic"]
        is_shoutout = isinstance(topic, str) and topic.strip().lower() == "shoutout"
        memory.upsert_caller(
            conn,
            row["caller_name"],
            topic=topic,
            shoutout_owed=True if is_shoutout else None,
        )

    # Prioritize: batch onto an open front priority break, else create one.
    slot_id = _open_priority_talk_slot(conn)
    if slot_id is None:
        slot_id = _front_create_slot(conn, "TALK", "hotline_tips", {})
    if slot_id is None:
        return None

    target = conn.execute(
        "SELECT * FROM schedule_slots WHERE id=?", (slot_id,)
    ).fetchone()
    intent = _intent_of(target)
    tip_ids = list(intent.get("tip_ids") or [])
    if tip_id not in tip_ids:
        tip_ids.append(tip_id)
    intent["tip_ids"] = tip_ids
    _write_intent(conn, slot_id, intent)
    conn.execute(
        "INSERT OR IGNORE INTO slot_tips (slot_id, tip_id) VALUES (?,?)",
        (slot_id, tip_id),
    )
    return slot_id


def inject_song_request(conn: sqlite3.Connection, req_id: int) -> Optional[dict[str, Any]]:
    """Resolve a song request into the playout (docs/03 §4).

    Library-match first via :func:`music_matcher.match_for_request`. On a match,
    set ``music_track_id`` + ``status='matched'`` and assign the track to the
    nearest PLANNED music slot that allows song_requests (intent ``track_id`` +
    ``shoutout`` = caller; ``slot_song_requests`` join). On NO match, set
    ``status='generated'`` (the schema's on-demand-track state) and RESERVE a
    music slot ~``GEN_LEAD_SLOTS`` ahead (intent ``pending_song_request_id``);
    we do NOT call EL Music here (phase 4) — we only reserve.

    Never mutates a locked/aired slot; never touches ``seq``. Returns a small
    result dict ``{resolution, slot_id?, music_track_id?}`` or None if the request
    is missing.
    """
    # local import to avoid a heavy import at module load
    from . import music_matcher

    row = conn.execute("SELECT * FROM song_requests WHERE id=?", (req_id,)).fetchone()
    if not row:
        return None
    request = dict(row)
    caller = request.get("dedication") or request.get("caller_name")

    # Remember the caller on intake (docs/03 §7): a song request names a caller we
    # should recognise next time and want to thank by name when the track airs.
    if request.get("caller_name"):
        memory.upsert_caller(
            conn, request.get("caller_name"), topic=request.get("description")
        )

    note = request.get("description")
    track = music_matcher.match_for_request(conn, request)
    if track:
        conn.execute(
            "UPDATE song_requests SET status='matched', music_track_id=? WHERE id=?",
            (track["id"], req_id),
        )
        # PRIORITY: front-inject a dedicated music slot so the dedication airs soon.
        base: dict[str, Any] = {"track_id": int(track["id"]), "song_request_id": req_id}
        if caller:
            base["shoutout"] = caller
        if note:
            base["dedication_note"] = note
        slot_id = _front_create_slot(conn, "MUSIC", "song_requests", base)
        if slot_id is not None:
            conn.execute(
                "UPDATE schedule_slots SET music_track_id=? WHERE id=? AND status='planned'",
                (int(track["id"]), slot_id),
            )
            conn.execute(
                "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) "
                "VALUES (?,?)",
                (slot_id, req_id),
            )
        return {
            "resolution": "matched",
            "slot_id": slot_id,
            "music_track_id": int(track["id"]),
        }

    # No library match → mark for on-demand generation and front-reserve a music
    # slot (the renderer picks up the generated track, or airs something kindred
    # with the promise). 'generated' is the schema's on-demand-track state.
    conn.execute(
        "UPDATE song_requests SET status='generated' WHERE id=?", (req_id,)
    )
    base = {"pending_song_request_id": req_id}
    if caller:
        base["shoutout"] = caller
    if note:
        base["dedication_note"] = note
    slot_id = _front_create_slot(conn, "MUSIC", "song_requests", base)
    if slot_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) VALUES (?,?)",
            (slot_id, req_id),
        )
    return {"resolution": "generating", "slot_id": slot_id, "music_track_id": None}


def assign_matched_request_to_slot(
    conn: sqlite3.Connection,
    req_id: int,
    track_id: int,
    request: Optional[dict[str, Any]] = None,
) -> Optional[int]:
    """Land a library-matched track into the nearest PLANNED music slot.

    Sets the slot intent's ``track_id`` + ``shoutout`` (caller) + ``song_request_id``,
    mirrors ``music_track_id`` onto the slot row, and records the
    ``slot_song_requests`` join. Never mutates a locked/aired slot or ``seq``.
    Returns the slot id, or None when no open music slot is available yet (the
    request stays ``matched`` for a later planning pass to pick up).
    """
    if request is None:
        row = conn.execute(
            "SELECT * FROM song_requests WHERE id=?", (req_id,)
        ).fetchone()
        request = dict(row) if row else {}
    caller = request.get("dedication") or request.get("caller_name")

    target = _first_planned_slot_for_role(
        conn, "MUSIC", require_data_source="song_requests"
    )
    if not target or target["status"] != "planned":
        return None
    intent = _intent_of(target)
    intent["track_id"] = track_id
    if caller:
        intent["shoutout"] = caller
    # Carry the caller's own words so the DJ can dedicate it with their story,
    # not just a bare name (docs/03 §7 → llm._intent_directions).
    note = request.get("description")
    if note:
        intent["dedication_note"] = note
    intent["song_request_id"] = req_id
    _write_intent(conn, target["id"], intent)
    conn.execute(
        "UPDATE schedule_slots SET music_track_id=? WHERE id=? AND status='planned'",
        (track_id, target["id"]),
    )
    conn.execute(
        "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) "
        "VALUES (?,?)",
        (target["id"], req_id),
    )
    return int(target["id"])


def reserve_slot_for_pending_request(
    conn: sqlite3.Connection,
    req_id: int,
    track_id: Optional[int] = None,
    request: Optional[dict[str, Any]] = None,
) -> Optional[int]:
    """Reserve a music slot ~``GEN_LEAD_SLOTS`` ahead for an un-matched request.

    The generation is async (phase 4 / the music router's background task), so we
    don't block a near slot — we mark the slot intent with
    ``pending_song_request_id`` (+ shoutout + optional pending ``track_id``) so the
    renderer waits for the generated track. Never mutates a locked/aired slot or
    ``seq``. Returns the reserved slot id or None.
    """
    if request is None:
        row = conn.execute(
            "SELECT * FROM song_requests WHERE id=?", (req_id,)
        ).fetchone()
        request = dict(row) if row else {}
    caller = request.get("dedication") or request.get("caller_name")

    target = _nth_planned_music_slot(
        conn, GEN_LEAD_SLOTS, require_data_source="song_requests"
    )
    if not target or target["status"] != "planned":
        return None
    intent = _intent_of(target)
    intent["pending_song_request_id"] = req_id
    if track_id is not None:
        intent["pending_track_id"] = track_id
    if caller:
        intent["shoutout"] = caller
    note = request.get("description")
    if note:
        intent["dedication_note"] = note
    _write_intent(conn, target["id"], intent)
    conn.execute(
        "INSERT OR IGNORE INTO slot_song_requests (slot_id, song_request_id) "
        "VALUES (?,?)",
        (target["id"], req_id),
    )
    return int(target["id"])


# ===========================================================================
# Admin views
# ===========================================================================


def clock_wheel_tail(conn: sqlite3.Connection, limit: int = 24) -> list[dict[str, Any]]:
    """Ordered tail (planned+rendering+ready) for the admin 'coming up' view.

    Carries each slot's resolved role + injected intent (tips/track/shoutout) so
    the admin can see what the Director queued and what the hotline pulled in.
    """
    rows = conn.execute(
        "SELECT s.*, sh.name AS show_name, sh.type AS show_type "
        "FROM schedule_slots s LEFT JOIN shows sh ON sh.id=s.show_id "
        "WHERE s.status IN ('planned','rendering','ready') "
        "ORDER BY s.seq LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]
