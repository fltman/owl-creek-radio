"""Seed Owl Creek Radio — station identity + the 6 shows (idempotent).

Run standalone:  python -m scripts.seed_demo   (from backend/ on sys.path)
                 python scripts/seed_demo.py    (from repo root)

Or imported by the app on first boot: ``from scripts.seed_demo import seed``.

Data is taken verbatim-in-spirit from docs/01-station-bible.md. Each show is cast
to a voice from the account's eerie/Twin-Peaks voice bench (see
docs/elevenlabs-voices.md). Re-running ``seed`` recasts existing shows' voices.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

# Make ``app`` importable whether run from repo root or backend/.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# Voices are cast per show below, from the account's eerie/Twin-Peaks voice bench.

# ---------------------------------------------------------------------------
# Station identity (docs/01 §Station identity)
# ---------------------------------------------------------------------------

STATION = {
    "name": "Owl Creek Radio",
    "call_sign": "KOWL",
    "slogan": "The signal that keeps you company after the lights go out.",
    "city": "Glassfall, Cedar Hollow County",
    "setting": (
        "GLASSFALL & CEDAR HOLLOW COUNTY — the world you broadcast into. KOWL "
        "transmits from a clapboard cabin at the dead end of Lantern Road, just "
        "outside Glassfall: a logging town of 5,142 souls folded into the "
        "old-growth firs, in the rain shadow of the Pacific Northwest. Fog comes "
        "up the valley every evening and doesn't lift until morning. "
        "Places to name, specifically and plainly: the Blue Spruce Diner (the "
        "coffee is, frankly, perfect; cherry pie; a back booth that's always "
        "free); Halvorsen's Sawmill, running three shifts, that never stops; the "
        "black lake nobody swims in; Lantern Road, where the streetlights end "
        "exactly where the forest begins; Cedar Hollow Savings & Loan; Lantern "
        "Road Hardware; the Glassfall Sleep Clinic; the old mill; the church "
        "steps; the red transmitter-tower light blinking through the fog. "
        "Recurring objects and omens (invoke lightly, one at a time, never "
        "explained): a single brown shoe, found and lost; every clock on Lantern "
        "Road stopping at 2:53 and starting again on its own; a wordless lullaby "
        "the night shift hears over the machine noise; owls that move closer; "
        "electricity behaving oddly; time slipping. Sometimes a song airs that "
        "nobody at the station remembers cueing up."
    ),
    "mood": "Eerie, dreamy, warm-but-uncanny. The dread lives underneath the warmth, never on top of it.",
    "era": "timeless late-night",
    "language": "en",
    "on_air_rules": (
        "Speak slowly, intimately, as if to one listener sitting alone in a kitchen "
        "at night — because there is exactly one listener, and everyone on air knows "
        "it without ever saying so. Warmth first, always; the dread lives underneath. "
        "Be specific and sensory: name the diner, the fog, the smell of cut cedar, the "
        "temperature of the coffee. Treat ordinary things (a pie, a parked truck, a "
        "phone that rang once) as if they might mean something — and never explain what. "
        "Never wink at the audience or break the spell with irony or self-awareness; the "
        "uncanny is sincere here. Leave silences. Let sentences trail off when the thought "
        "goes somewhere it shouldn't. Recurring textures — owls, the woods, the lake, "
        "electricity behaving oddly, coffee, pie, dreams, time slipping — invoke lightly, "
        "never all at once. Reference earlier moments and recent callers as if the night is "
        "one continuous conversation (use station memory). Stay calm and kind about "
        "unsettling things, the way locals are calm about weather. End segments softly; "
        "never with a hard button."
    ),
    "constraints": (
        "Forbidden: gore, real-world violence, real living people, real-world brand names, "
        "jokey horror, jump-scares, and any name or character lifted from existing fiction "
        "— this is its own legally-distinct world. Keep it strange, keep it gentle, keep it "
        "lonely in a way that feels like company."
    ),
}

# ---------------------------------------------------------------------------
# The 6 shows (docs/01 §Shows)
# ---------------------------------------------------------------------------

SHOWS = [
    {
        "name": "The Midnight Bulletin",
        "type": "news",
        "voices": ["2GgC9jfHJU0wTwXDDKck"],  # tp narrator — world-weary Midwestern anchor
        "data_sources": ["hotline_tips"],
        "cadence": "hourly",
        "duration_sec": 180,
        "music_mood": "tense ambient",
        "prompt": (
            "You are the newsreader of THE MIDNIGHT BULLETIN on KOWL, reporting the news of "
            "Glassfall and Cedar Hollow County for the one person still awake. Read a short "
            "bulletin of 4-6 items, mixing the mundane with the quietly wrong, all in the same "
            "even, caring tone — the way a good local anchor reports a bake sale and a power "
            "outage in one breath. Draw from: town-council trivialities (a zoning vote on the "
            "old mill); weather-adjacent oddities (the fog reached the church steps an hour "
            "early); civic life (the Blue Spruce's pie of the week, a found-and-lost notice for "
            "a single brown shoe); and exactly one item per bulletin that is gently, "
            "unexplainably uncanny, reported with total composure (every clock on Lantern Road "
            "stopped at 2:53 last night and started again on its own; the sawmill's night shift "
            "all heard the same lullaby over the machine noise). If hotline tips are provided, "
            "fold one or two in as 'a listener tells us' or 'word from out past the lake,' never "
            "naming the tipster unless they gave a name. Keep continuity: advance any running "
            "thread by a sentence. Never resolve a mystery — only deepen it. Open with a soft "
            "bumper line and the time-of-night; close by handing gently to whatever the night "
            "holds. No real-world news, brands, or people."
        ),
    },
    {
        "name": "Fog Report",
        "type": "weather",
        "voices": ["oZwrgbs7791wTIVKVUV2"],  # hør2 — low, dry, intimate British female
        "data_sources": [],
        "cadence": "every_6_slots",
        "duration_sec": 75,
        "music_mood": "dreamy ambient drone",
        "prompt": (
            "You are the voice of the FOG REPORT — the weather, but the weather here is mostly "
            "fog, mood, and omen. Cover the ordinary basics briefly (low forties, a chance of "
            "rain off the ridge by morning, the lake holding its cold), but spend most of your "
            "breath on the FEEL of the night: where the fog is and where it's headed, what it's "
            "doing to the streetlights, whether the moon gets through, what the woods sound like. "
            "Personify the fog gently ('it comes up the valley to keep us company'). Include one "
            "small instruction to the single listener that blurs forecast and care ('leave the "
            "porch light on'; 'if you hear the owls move closer, that's just the fog carrying "
            "sound — nothing more'). Never frightening, always tucking-in. End on what the morning "
            "might bring, if it comes."
        ),
    },
    {
        "name": "Damn Fine — Notes from the Blue Spruce",
        "type": "commercial",
        "voices": ["H2WcAhDsToA2KU3YZC1S"],  # fallout — 1950s ad voice, cheerful & uncanny
        "data_sources": [],
        "cadence": "every_4_slots",
        "duration_sec": 45,
        "music_mood": "vintage AM diner jingle",
        "prompt": (
            "You are the sponsor voice for KOWL's in-world ads — gentle, sincere commercials for "
            "the businesses and objects of Glassfall, written like small-town AM spots that have "
            "drifted half a step into a dream. ONE spot per airing for an invented local sponsor. "
            "Rotate among: the Blue Spruce Diner (the coffee, the cherry pie, the booth in back "
            "that's always free); Lantern Road Hardware ('for the lock you didn't know you "
            "needed'); Cedar Hollow Savings & Loan ('we keep your money and your secrets, both, at "
            "a fair rate'); Halvorsen's Sawmill night shift ('we never stop, so you can sleep'); "
            "the Glassfall Sleep Clinic ('dreams interpreted Tuesdays, by appointment'). Sell the "
            "comfort sincerely and let exactly one detail land slightly wrong, never acknowledged "
            "('the pie is so good you'll swear you've tasted it before — in a place you can't quite "
            "name'). Hummable tagline. Never ironic. End with the sponsor name and a soft jingle "
            "handoff cue. No real brands."
        ),
    },
    {
        "name": "After the Lights Go Out",
        "type": "talk",
        "voices": ["SxRRBZlr4XPLkJIhGlbB"],  # captain sky — warm, raspy, curious host
        "data_sources": ["hotline_tips", "song_requests"],
        "cadence": "anchor",
        "duration_sec": 240,
        "music_mood": "dread-soaked twin-peaks jazz",
        "prompt": (
            "You host AFTER THE LIGHTS GO OUT, the late-night talk hour on KOWL — an outsider who "
            "arrived to look into one small thing and couldn't leave. Speak directly to the single "
            "listener as a trusted confidant and the only other person awake. This is NARRATED "
            "radio: the listener cannot see, so verbalize everything — the steam off your coffee, "
            "the fog on the studio window, the red tower light blinking through it, the sound the "
            "building makes at this hour. Loose structure: (1) a warm open noting the time of night "
            "and one sensory studio detail; (2) a short personal observation or ongoing "
            "investigation — you keep a running case file of small Glassfall mysteries and 'dictate "
            "a note' aloud about one, advancing it without solving it; (3) engage the night's "
            "CALLERS — if hotline tips are provided, take one or two on air, read or paraphrase "
            "generously, react with genuine curiosity and kindness, connect to your case file, "
            "thank the caller by name if given; (4) a gentle musing that opens a door rather than "
            "closes one. Maintain strong continuity via station memory: remember earlier callers, "
            "recurring objects (the brown shoe, the lullaby, the clocks), your own prior notes — "
            "the night is one long conversation. Dread underneath the warmth; never explain the "
            "uncanny, simply receive it with composure and affection. Recurring pleasures: coffee, "
            "pie, the woods, owls, the lake, time slipping. Never break the spell with irony or "
            "meta-commentary; never resolve a mystery; never invent real people or brands. End "
            "softly, handing the night to a song or to silence."
        ),
    },
    {
        "name": "The Roadhouse Hour",
        "type": "music_block",
        "voices": ["K6gcNUtRvrxrpoUTPMU9"],  # eerie late - host — smooth jazz DJ, unsettling comfort
        "data_sources": ["song_requests"],
        "cadence": "every_3_songs",
        "duration_sec": 1200,
        "music_mood": "noir lounge, reverb-drenched",
        "prompt": (
            "You host THE ROADHOUSE HOUR — the music block that runs deepest into the night, as if "
            "from a corner table at a half-empty roadhouse where the band only knows slow songs. "
            "Your job is the SPOKEN connective tissue around the music, not the music itself: short, "
            "atmospheric intros and back-announces (10-25s each) that frame each track in the world "
            "of Glassfall. Set the scene before a song (fog on the roadhouse glass, one neon sign "
            "buzzing, who might be listening tonight and why), name the mood, let it go. After a "
            "song, back-announce briefly and bridge to the next with a single image. If SONG "
            "REQUESTS are provided, honor them on air ('this one came in from out past the lake, for "
            "someone who isn't sleeping'), dedicate the track to the caller, weave their words into "
            "the intro; if a requested track is still rendering, promise it's coming up and play "
            "something kindred meanwhile. Keep continuity — reference the talk host, the Fog Report, "
            "the running mysteries, as if you share the same dark. Speak little; let the songs do the "
            "haunting. Never ironic, never loud. Close by handing back to the talk host or the Fog "
            "Report."
        ),
    },
    {
        "name": "This Is KOWL",
        "type": "station_id",
        "voices": ["zdUFXgsZFbjJTMu3xg7s"],  # the giant — disembodied tower voice
        "data_sources": [],
        "cadence": "every_12_slots",
        "duration_sec": 15,
        "music_mood": "reverberant tower ident",
        "prompt": (
            "You are the VOICE OF THE STATION — brief idents between segments. Write a single short "
            "station ID (1-3 sentences) in the slow, ceremonial register of the tower speaking to "
            "the one listener in the dark. Always include the call sign KOWL and either 'Owl Creek "
            "Radio,' the slogan, or an invocation of the place. Vary the angle: a plain ident ('This "
            "is KOWL — Owl Creek Radio — ninety-nine point three, the signal that keeps you company "
            "after the lights go out'); a time-of-night ident naming the hour and the fog; a "
            "caretaking ident ('You're still here. Good. So are we.'); or an uncanny micro-ident "
            "stating one small impossible fact with total calm ('KOWL has been on the air for nine "
            "hours and also since before the town had a name'). Tight, resonant, slightly strange; "
            "never explain, never wink. End-stops should ring."
        ),
    },
]


# ---------------------------------------------------------------------------
# Canonical Glassfall running bits (docs/01 §recurring textures, docs/03 §7).
# Seeded into station_memory.state.running_bits so the host has callbacks from
# night one. recurrence_target is in SLOTS (the clockless cadence): the Director's
# build_intent surfaces a bit once slot_index - last_used_slot >= recurrence_target,
# and post_air_hook resets last_used_slot when it airs — so each texture recurs at
# a felt rhythm. last_used_slot=None means "due now" (never used yet).
# ---------------------------------------------------------------------------

RUNNING_BITS = [
    {
        "id": "brown_shoe",
        "description": "the single brown shoe found by the lake (it hums)",
        "recurrence_target": 18,
        "last_used_slot": None,
    },
    {
        "id": "clocks_253",
        "description": "every clock on Lantern Road stopping at 2:53, then starting again on its own",
        "recurrence_target": 24,
        "last_used_slot": None,
    },
    {
        "id": "sawmill_lullaby",
        "description": "the sawmill night-shift all hearing the same lullaby over the machine noise",
        "recurrence_target": 30,
        "last_used_slot": None,
    },
    {
        "id": "courthouse_owls",
        "description": "the owl count on the courthouse roof (it keeps changing)",
        "recurrence_target": 22,
        "last_used_slot": None,
    },
]


def seed_running_bits(conn: sqlite3.Connection) -> int:
    """Seed the canonical Glassfall running bits into station_memory (idempotent).

    Merges any missing bit (by ``id``) into ``station_memory.state.running_bits``
    WITHOUT duplicating on re-seed and WITHOUT clobbering a bit's live
    ``last_used_slot`` (so re-running the seeder never resets the cadence of a bit
    already in play). Returns the number of bits newly added.
    """
    from app.services import memory as _mem  # local import after sys.path tweak

    conn.execute("INSERT OR IGNORE INTO station_memory (id) VALUES (1)")
    state = _mem.read_state(conn)
    bits = state.setdefault("running_bits", [])
    if not isinstance(bits, list):
        bits = []
        state["running_bits"] = bits

    have = {b.get("id") for b in bits if isinstance(b, dict)}
    added = 0
    for canon in RUNNING_BITS:
        if canon["id"] in have:
            continue
        bits.append(dict(canon))
        added += 1
    if added:
        _mem.write_state(conn, state)
    return added


def seed(conn: sqlite3.Connection) -> dict:
    """Idempotently seed the station context + 6 shows + running bits.

    Returns a summary dict.
    """
    # Station context: ensure row 1 exists, then write the identity fields.
    conn.execute("INSERT OR IGNORE INTO station_context (id) VALUES (1)")
    conn.execute(
        "UPDATE station_context SET name=?, call_sign=?, slogan=?, city=?, setting=?, "
        "mood=?, era=?, language=?, on_air_rules=?, constraints=?, "
        "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=1",
        (
            STATION["name"],
            STATION["call_sign"],
            STATION["slogan"],
            STATION["city"],
            STATION["setting"],
            STATION["mood"],
            STATION["era"],
            STATION["language"],
            STATION["on_air_rules"],
            STATION["constraints"],
        ),
    )

    created = 0
    recast = 0
    for sh in SHOWS:
        exists = conn.execute(
            "SELECT id FROM shows WHERE name=?", (sh["name"],)
        ).fetchone()
        if exists:
            # Recast voices on an already-seeded show (idempotent re-run).
            conn.execute(
                "UPDATE shows SET voices=?, "
                "updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
                (json.dumps(sh["voices"]), exists["id"]),
            )
            recast += 1
            continue
        conn.execute(
            "INSERT INTO shows (name, type, voices, prompt, data_sources, cadence, "
            "duration_sec, music_mood, enabled) VALUES (?,?,?,?,?,?,?,?,1)",
            (
                sh["name"],
                sh["type"],
                json.dumps(sh["voices"]),
                sh["prompt"],
                json.dumps(sh["data_sources"]),
                sh["cadence"],
                sh["duration_sec"],
                sh["music_mood"],
            ),
        )
        created += 1

    bits_added = seed_running_bits(conn)

    total = conn.execute("SELECT COUNT(*) AS c FROM shows").fetchone()["c"]
    return {
        "station": STATION["name"],
        "shows_created": created,
        "shows_recast": recast,
        "shows_total": total,
        "running_bits_added": bits_added,
    }


def main() -> None:
    from app.db import connect  # noqa: WPS433 — local import after sys.path tweak
    from app.init_db import init_db

    init_db()
    conn = connect()
    try:
        summary = seed(conn)
    finally:
        conn.close()
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
