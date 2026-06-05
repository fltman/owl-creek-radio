# Interactive Radio Station — Design & Plan

A personal, AI-driven radio station that runs in the browser. You define the
station's world and its shows in plain language; an AI program director builds a
rolling schedule and renders each program on the fly (voices, music, jingles)
ahead of a moving playhead. A call-in hotline lets you leave tips and request
songs that later surface inside the shows.

**Audience: one (you).** This is a personal automation system, not a public
broadcast service — so no CDN, no multi-listener streaming, no scaling concerns.

---

## 1. Core mental model — a "playout engine"

What makes this feel like *radio* (not a playlist) is that it is **simulated-live**:
a single playhead is always moving, and the AI generates content *ahead* of it
into a buffer — exactly like a real radio automation system, but the automation
is an LLM.

```
Station Context (city / mood / station identity)
        │
        ▼
  Program Director ──> rolling schedule (clock wheel)
        │              e.g. :00 news · :05 song · :08 weather · :10 ad · :12 talk …
        ▼
  Segment Renderer ──> for each upcoming slot:
        │                1. LLM writes the script (reads tips/requests + memory)
        │                2. ElevenLabs TTS renders the voice(s)
        │                3. music service renders / fetches the track
        │                4. ffmpeg mixes voiceover + bed + jingle → one audio file
        ▼
  Playout Queue ──> buffers ~10 min ahead; has fallback bed so it never gaps
        │
        ▼
  Player (browser) ──> drains the queue; shows "now playing" + "coming up"
        ▲
        │
  Hotline (ElevenLabs agent) ──> tips & song requests ──> DB ──> feeds Renderer
```

**Key principle:** rendering is async and ahead-of-time; playback is just
draining a queue. This decouples "the AI is slow / costs money" from "the stream
must never gap."

---

## 2. Decisions locked in

| Question        | Decision |
|-----------------|----------|
| Broadcast model | **Single-user**, simulated-live feel. Queue drained by one browser; no streaming infra. |
| Music           | **Hybrid** — pre-built library (batch) + on-demand generation for fresh/requested tracks. |
| Hotline         | **In-browser voice call** (WebRTC → ElevenLabs Conversational AI agent). No telephony. |
| LLM provider    | **OpenRouter**, model **`google/gemini-3.5-flash`**, for all script + Director generation. |
| Station vibe    | **Twin Peaks–flavored** — eerie/dreamy Pacific-Northwest small-town mystery (its own legally-distinct world). Realized as **Owl Creek Radio (KOWL 99.3)**, broadcasting from Glassfall, Cedar Hollow County — see [`docs/01-station-bible.md`](./docs/01-station-bible.md). |
| Time model      | **Free-running** continuous loop — no real wall-clock schedule; the Director just keeps choosing the next slot forever. |

## Detailed specs

This high-level plan is fleshed out into build-ready specs in [`docs/`](./docs/):

1. [Station Bible](./docs/01-station-bible.md) — Owl Creek Radio identity, the 6 shows (with full prompts), jingles, music palette.
2. [API & Data Model](./docs/02-api-and-data-model.md) — every REST endpoint, the complete SQLite DDL, env vars, repo file tree.
3. [Scheduler](./docs/03-scheduler.md) — the free-running Program Director / clock-wheel algorithm (pseudocode).
4. [Renderer](./docs/04-renderer.md) — segment render pipeline + **verified** ffmpeg ducking/loudnorm/fallback commands.
5. [Capabilities Research](./docs/05-capabilities-research.md) — verified ElevenLabs Music + ElevenAgents + OpenRouter findings, with sources.
6. [Suno Production Sheet](./docs/06-suno-prompts.md) — copy-paste Title/Lyrics/Music-Style prompts for jingles, the Roadhouse Hour songs, and instrumental show beds.
7. [Hotline Setup](./docs/07-hotline-setup.md) — ElevenAgents agent config (system prompt, data-collection items, client tools, webhook) + the exact `.env` vars to go live.

---

## 3. Components

### 3.1 Station Context
A single editable document defining the whole world:
- **City / setting** — where the station "broadcasts" from
- **Mood / genre / era** — tone of the whole station
- **Station identity** — name, call sign, slogan, on-air personality rules
- **Global constraints** — language, what's allowed/forbidden on air

This is injected into every script-generation prompt as the top-level system
context.

### 3.2 Shows
A show is a stored definition the Director can schedule:

| Field         | Meaning |
|---------------|---------|
| `name`        | e.g. "Morning News", "Weather", "The Late Show" |
| `type`        | `news` · `weather` · `commercial` · `talk` · `music_block` · `station_id` |
| `voices`      | one or more ElevenLabs voice IDs (the host(s)) |
| `prompt`      | describes format, tone, structure of the show |
| `data_sources`| what it may pull: `hotline_tips`, `song_requests`, none |
| `cadence`     | how often the Director should schedule it (e.g. hourly, every 3 songs) |
| `duration`    | target length (guides script length + slot allocation) |

### 3.3 Program Director
The scheduler. Given the active shows and their cadences, it assembles a
**clock wheel** for the upcoming hour(s) — the ordered list of slots. It balances
talk vs music, places news/weather on natural beats, inserts station IDs and
commercials, and reacts to fresh hotline input (e.g. bumping a requested song
into an upcoming music block).

Output: an ordered list of *planned slots* (show + intent), not yet rendered.

### 3.4 Segment Renderer
Turns a planned slot into a finished, playable audio file:
1. **Script** — LLM writes the segment using: station context + show prompt +
   relevant tips/requests + station memory.
2. **Voice** — ElevenLabs TTS per speaker; emotion tags supported.
3. **Music** — fetch from library or generate on demand (see §4).
4. **Mix** — ffmpeg combines voiceover + music bed + jingle/stinger into one file
   with proper levels (ducking the bed under speech).

Renders run ahead of the playhead, oldest-planned-slot first, into the queue.

### 3.5 Playout Queue + Player
- Backend keeps the next N slots **rendered and ready**.
- Browser player requests the next item and plays it; reports progress so the
  backend knows the playhead position and how far to render ahead.
- **Gap protection (3-rung ladder):** when no real slot is `ready`, `/player/next`
  bridges the gap — cheapest, most-interesting-first — without consuming the queue:
  1. **Evergreen filler** *(preferred)* — a pool of short, pre-rendered, in-world
     Glassfall community announcements voiced by the station ("the all-you-can-read
     buffet at the library runs through Sunday… they've asked us to mention the quiet
     room is, again, locked from the inside"). Generated **once** in batch (LLM script
     → ElevenLabs TTS → mp3), reused forever, rotated so they don't repeat. Costs a
     little to build, **nothing** to play. Keeps a gap feeling like *radio*, not error.
  2. **Mood-matched ambient bed** — the synthesized "Fog Roll" loop, if no unplayed
     evergreen is available.
  3. **Plain ambient loop** — absolute last resort, so it's never silent.
  Each rung is `is_fallback` (doesn't air a real slot or advance `seq`); the player
  keeps polling and switches to the real segment the instant it's `ready`.

### 3.6 Hotline
- In-browser **Call** button → WebRTC session with an ElevenLabs Conversational
  AI agent.
- The agent's only job: have a short natural chat and extract **structured
  output** — a *tip* (text + topic) or a *song request* (description / title /
  vibe) or a *shoutout*.
- Result is written to the DB, tagged, and becomes available to the Renderer for
  relevant shows.

### 3.7 Station Memory
A running state document so the station has continuity:
- recent callers, running jokes, recurring bits
- what was said in recent segments (so hosts can reference earlier moments)
- pending requests not yet aired
Read by the Renderer on every script generation; updated after each segment airs.

---

## 4. Music strategy (hybrid)

| Need | Source |
|------|--------|
| Beds, jingles, station IDs, general catalog | **Pre-built library**, generated offline in batch via the Suno browser-automation skill, tagged by mood/genre/tempo. |
| Fresh tracks & answering specific song requests | **ElevenLabs Music API** (in-stack, callable on the fly). |
| Real-time fallback during gaps | Library beds (zero latency, zero cost). |

Notes:
- Generation is slow (30–60s+) and costs money per track → **cache aggressively**
  and prefer the library for routine playout.
- Suno has **no official API** → it is used only for *offline batch* library
  builds via the existing browser skill, never in the real-time path.
- A song request from the hotline may either match an existing library track or
  trigger an on-demand generation queued for a later music block.

---

## 5. Tech stack

- **Frontend:** React + Vite + TypeScript + Tailwind. Player, now-playing/coming-up,
  hotline call button, admin (edit station context + shows).
- **Backend:** FastAPI (Python). Director, Renderer, queue, hotline intake.
- **DB:** SQLite (single user — no need for Postgres).
- **Audio:** ffmpeg for mixing/ducking.
- **AI:** ElevenLabs (TTS + Music + Conversational AI). LLM for scripts/Director
  (OpenRouter or Claude API).
- **Offline tooling:** Suno browser-automation skill for batch music library.

---

## 6. Data model (first pass)

```
station_context   (singleton: city, mood, identity, constraints)
shows             (id, name, type, voices[], prompt, data_sources[], cadence, duration)
schedule_slots    (id, show_id, planned_at, status: planned|rendering|ready|aired, audio_path)
tips              (id, created_at, topic, text, used_in_slot_id?)
song_requests     (id, created_at, description, status: pending|matched|generated|aired, track_id?)
music_tracks      (id, source: library|elevenlabs, mood, genre, tempo, path, prompt)
station_memory    (running state doc / append-only event log)
```

---

## 7. Build phases (MVP-first) — ✅ ALL COMPLETE

1. ✅ **Skeleton + one show end-to-end.** FastAPI + React + SQLite; one segment
   rendered LLM script → ElevenLabs TTS → playable file. *Core loop proven.*
2. ✅ **Playout queue + player.** Buffer-ahead worker; browser drains the queue;
   `RENDER_DRY_RUN` mode; never-gap fallback bed. *Feels live.*
   - 2.5 ✅ **Evergreen filler** — rotating in-world community bulletins fill gaps
     before the ambient bed (3-rung ladder).
3. ✅ **Free-running Program Director** — clock wheel + cadence kinds + spacing +
   degrade chains; tip/song-request injection; `station_memory` callbacks.
4. ✅ **Music: library + on-demand.** 40 Suno tracks imported; music_block plays
   real songs (DJ dedication + track, loudnorm); sung idents; least-recently-played
   rotation; guarded on-demand ElevenLabs Music v2; bed ducking under spoken shows.
5. ✅ **Hotline.** In-browser ElevenLabs agent → client-tool + signed webhook
   reconciliation + pull-fallback → injected by the Director. See
   [`docs/07-hotline-setup.md`](./docs/07-hotline-setup.md).
6. ✅ **Station memory / continuity** — post-air recaps, remembered callers, seeded
   Glassfall running bits on cadence, continuity digest fed to the writer.

**Status:** all phases built, committed, and green — **92 backend tests pass**,
frontend builds clean. Remaining one-time/owner steps: create the ElevenAgents
hotline agent (then set `ELEVENLABS_AGENT_ID`/`VITE_ELEVENLABS_AGENT_ID`) and,
optionally, `python scripts/make_evergreens.py` to render the real bulletins.

---

## 8. Hard parts (designed for up front)

1. **Never gap the stream** — buffer-ahead + fallback bed + render-ahead depth
   tuned to generation latency.
2. **Continuity** — the station-memory doc is what makes hosts feel like they
   remember the world; without it every segment is amnesiac.
3. **Music cost/latency** — caching + library-first playout keeps it affordable
   and gap-free; on-demand generation is reserved for moments that warrant it.
4. **Levels/mixing** — speech must duck the bed; jingles need consistent loudness
   (normalize, like the FFmpeg sync/normalization patterns used elsewhere).

---

## 9. Open questions

**Resolved** (see decisions table + `docs/`): LLM provider (OpenRouter,
`google/gemini-3.5-flash`), station vibe (Owl Creek Radio / KOWL), time model
(free-running). Render budget has working defaults (`RENDER_BUFFER_SECONDS=600`,
`SCHEDULE_PLAN_AHEAD=12`) — tunable from underrun telemetry.

**Still needed before/while building:**
- **API credentials** — `ELEVENLABS_API_KEY` (TTS + Music; paid tier for Music) and the
  Conversational AI `ELEVENLABS_AGENT_ID` + `ELEVENLABS_WEBHOOK_SECRET`. (OpenRouter key
  is on hand.)
- **Voice casting** — pick the actual ElevenLabs voice IDs for the 6 shows' hosts (the
  bible describes the *character* of each voice; we map them to real voice IDs when we wire
  TTS). Phase 1 needs just one (the talk host).
- **ElevenLabs Music pricing/latency** — confirm in-account (not publicly itemized); decide
  how much library to pre-build via the Suno batch vs. generate on demand.
