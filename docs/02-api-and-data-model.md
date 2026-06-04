# API Contract & Data Model

Backend: **FastAPI + SQLite**. Frontend: **React + Vite + TS + Tailwind**.
Single user (no auth on admin/player; hotline webhook authed via ElevenLabs HMAC).
Base URL `/api`. JSON bodies/responses. Timestamps ISO-8601 UTC.

> **Free-running time:** there is no wall-clock schedule. Ordering is by a
> monotonic key `schedule_slots.seq` (REAL, so manual inserts can drop between two
> slots at e.g. `41.5` without renumbering). The Director appends to the tail; the
> browser drains from the head of the not-yet-aired set. `planned_at`/`aired_at`
> are bookkeeping only, never used to decide what plays when.

---

## REST endpoints

### Station Context (singleton)
- `GET /api/station-context` → the single row (lazily created with defaults).
- `PUT /api/station-context` → partial update (only provided keys written). This
  document is injected as top-level system context into every script prompt.

```jsonc
{ "id": 1, "name": "Owl Creek Radio", "call_sign": "KOWL", "slogan": "The signal that keeps you company after the lights go out.",
  "city": "Glassfall, Cedar Hollow County", "mood": "eerie, dreamy, warm-but-uncanny",
  "era": "timeless late-night", "language": "en",
  "on_air_rules": "Hosts speak slowly, never break the fourth wall...",
  "constraints": "No real brands. No graphic violence. Keep it surreal, not gory.",
  "writer_model": "google/gemini-3.5-flash", "director_model": "google/gemini-3.5-flash",
  "updated_at": "2026-06-04T12:00:00Z" }
```

### Shows (CRUD)
- `GET /api/shows?enabled=true|false` → list
- `POST /api/shows` → create (201)
- `GET /api/shows/{id}` | `PUT /api/shows/{id}` | `DELETE /api/shows/{id}`
  (soft-delete to `enabled=false` if referenced by a non-aired slot; `?hard=true`
  forces, `409` if any slot already `aired`).

```jsonc
{ "id": 1, "name": "The Midnight Bulletin", "type": "news",
  "voices": ["EXAVITQu4vr4xnSDxMaL"], "prompt": "...",
  "data_sources": ["hotline_tips"], "cadence": "every_12_slots",
  "duration_sec": 180, "music_mood": "tense ambient", "enabled": true }
```
`type ∈ news|weather|commercial|talk|music_block|station_id`.
`data_sources ⊆ hotline_tips|song_requests`. `cadence` is a free-form Director hint
(`hourly`, `every_6_slots`, `every_3_songs`, `rare`).

### Program Director
- `POST /api/director/plan` body `{count?, reason?}` → append `planned` slots to the
  tail until the plan-ahead target is met → `{appended, planned_total, slots[]}`.
- `GET /api/director/clock-wheel` → ordered tail (planned+rendering+ready) for the
  admin "coming up" view.

### Schedule Slots
- `GET /api/slots?status=&limit=&before_seq=&after_seq=` → default = active window
  (last 5 aired + all not-yet-aired) by `seq`.
- `GET /api/slots/{id}` → full slot (script, composition_log).
- `POST /api/slots` body `{show_id, intent, song_request_ids?, after_seq?}` →
  manual insert (gap-seq) (201).
- `DELETE /api/slots/{id}` → allowed only for `planned|ready|failed` (else `409`).
- `POST /api/slots/{id}/requeue` → reset `failed`/`ready` back to `planned`.

### Render Queue
- `GET /api/render/status` → buffer health (drives the dashboard / gap warnings):
```jsonc
{ "worker_running": true, "current_render_slot_id": 43,
  "buffer": { "ready_count": 3, "ready_seconds": 540, "target_seconds": 600, "planned_count": 5, "rendering_count": 1 },
  "playhead": { "current_slot_id": 41, "current_seq": 41, "offset_sec": 22.4, "ready_ahead_seconds": 540 },
  "gap_risk": false, "last_error": null }
```
- `POST /api/render/tick` → render the oldest `planned` now (tests/cron) (202).
- `POST /api/render/slot/{id}` → force-render one slot, jump the queue (202/409).
- `POST /api/render/worker` body `{running: bool}` → start/stop the background loop.

### Player / Playhead (browser drains the queue)
- `GET /api/player/now-playing` → current slot + `offset_sec` (reflects persisted
  `playout_state`, so reload resumes mid-slot); `204` if nothing airing yet.
- `GET /api/player/next?finished_slot_id=` → **the core queue-drain call.**
  Atomically marks the finished slot `aired` + fires the post-air memory hook, then
  returns the lowest-`seq` `ready` slot. If none ready, returns the evergreen
  fallback bed (`id:-1`, `is_fallback:true`) **without consuming a real slot**.
- `POST /api/player/progress` body `{slot_id, offset_sec, playing}` → heartbeat
  (~every 3s); persists position, returns `{ready_ahead_seconds, should_prefetch}`.
- `GET /api/player/coming-up?limit=5` → the "coming up next" rail.

### Hotline Intake (ElevenLabs Conversational AI) — see [05-capabilities-research](./05-capabilities-research.md)
- `POST /api/hotline/client-tool` body `{action, conversation_id, payload}` →
  real-time client-tool sink (`add_song_request|add_tip|add_shoutout`). Writes a
  provisional row keyed by `conversation_id`, returns `{ok, ..._id, spoken_confirmation}`
  (enable "Wait for response" on the tool so the on-air UI updates instantly).
- `POST /api/hotline/webhook` → durable `post_call_transcription` webhook. Verifies
  `elevenlabs-signature` HMAC with `ELEVENLABS_WEBHOOK_SECRET`, then promotes the
  provisional rows to final typed records from `analysis.data_collection_results`.
  `401` on bad signature. **Reconciliation key = `conversation_id`** (client-tool row
  and webhook row are merged, not duplicated).
- `POST /api/hotline/tips` | `POST /api/hotline/song-requests` → manual/admin intake.
- `GET /api/hotline/conversations/{conversation_id}` → pull-based fallback (proxies
  the ElevenLabs GET-conversation endpoint) if you don't run a webhook listener.

**Data-collection items to configure on the agent:** `song_request` (String),
`artist` (String), `caller_name` (String), `is_explicit` (Boolean),
`tip_topic` (String), `tip_summary` (String).

### Tips / Song Requests / Music / Memory
- `GET/PUT/DELETE /api/tips` and `/api/song-requests` (with `status` filters).
- `POST /api/song-requests/{id}/fulfill` → match a library track by mood/genre/tempo;
  if none, generate via ElevenLabs Music (queued) → `{resolution: matched|generating}`.
- `GET /api/music?source=&mood=&genre=&tempo=&role=&q=` → library list.
  `role ∈ bed|jingle|station_id|track|stinger|fallback`.
- `POST /api/music` → register an existing file (Suno-batch import).
- `POST /api/music/generate` body `{prompt, music_length_ms, output_format,
  force_instrumental, role, song_request_id?}` → async EL Music gen (202),
  row goes `generating → ready`. `music_length_ms ∈ 3000–600000`.
- `GET /api/music/{id}/status` | `DELETE /api/music/{id}`.
- `GET /api/memory` → continuity doc + recent events. `PUT /api/memory` → merge state.
  `POST /api/memory/events` → append (used by the post-air hook). `GET /api/memory/events`.

### Health / media
- `GET /api/health` → `{ok, db, renderer, ffmpeg}`.
- `GET /media/{path}` → `StaticFiles` with **HTTP Range** so `<audio>` can seek/resume.

---

## Contract decisions (the load-bearing notes)

1. **Free-running time** — `seq` (REAL) is the only ordering; gap-insert instead of
   renumbering.
2. **Browser drives the playhead** — on load `GET /player/now-playing` (else `/next`);
   play in one `<audio>`; every ~3s `POST /player/progress` (persists position,
   returns `should_prefetch` to preload the next slot); on `ended`,
   `GET /player/next?finished_slot_id=` which atomically airs the finished slot, fires
   the memory hook, and returns the next ready one. Playback is pure queue draining.
3. **Gap protection** — `/player/next` with no ready slot returns the evergreen
   fallback bed without consuming a slot or advancing `seq`; the browser loops it and
   keeps polling. Every `/next` and `/progress` nudges the render worker to top up.
4. **Render-ahead** — a background loop keeps two buffers full: the Director keeps
   `SCHEDULE_PLAN_AHEAD` `planned` slots at the tail; the renderer turns the oldest
   `planned` into `ready` until `RENDER_BUFFER_SECONDS` of ready audio exists ahead of
   the playhead. `planned → rendering → ready (→ aired)` or `→ failed` (requeue).
5. **ffmpeg mixing** — concat **filter** (never the demuxer), all inputs normalized to
   one canonical format first; duck the bed under speech + loudnorm. See
   [04-renderer](./04-renderer.md).
6. **Hotline — three intake paths** — real-time client tool (instant UI) + durable
   signed post-call webhook (typed record) + pull fallback; merged on `conversation_id`.
7. **Models** — `google/gemini-3.5-flash` for **both** writer and Director (locked).
   Configurable per-station in `station_context` and via env; optional upgrade path:
   route marquee shows to a stronger writer model (e.g. `anthropic/claude-opus-4.8`)
   by `show.tier`. Re-check OpenRouter slugs before hardcoding.
8. **Music hybrid** — `music_tracks.source = library` (Suno batch, imported offline)
   or `elevenlabs` (on-demand). A request is fulfilled by matching a library track
   first (zero latency/cost), generating only when no match — keeping the real-time
   path cheap and gap-safe. Suno is never in the real-time path (no official API).
9. **Continuity** — `station_memory` (singleton JSON) read by the renderer on every
   script gen; `station_memory_events` append-only log written by the post-air hook.
10. **Static media** — slot audio + music served at `/media` with Range support.

---

## SQLite schema (source of truth → `backend/app/schema.sql`)

PRAGMAs set at connection time (not in DDL): `journal_mode=WAL`,
`foreign_keys=ON`, `busy_timeout=5000`.

```sql
PRAGMA foreign_keys = ON;

-- station_context : singleton (CHECK id = 1)
CREATE TABLE station_context (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    name            TEXT    NOT NULL DEFAULT 'Owl Creek Radio',
    call_sign       TEXT,
    slogan          TEXT,
    city            TEXT,
    mood            TEXT,
    era             TEXT,
    language        TEXT    NOT NULL DEFAULT 'en',
    on_air_rules    TEXT,
    constraints     TEXT,
    writer_model    TEXT    NOT NULL DEFAULT 'google/gemini-3.5-flash',
    director_model  TEXT    NOT NULL DEFAULT 'google/gemini-3.5-flash',
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- shows : schedulable program definitions
CREATE TABLE shows (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT    NOT NULL,
    type          TEXT    NOT NULL CHECK (type IN
                    ('news','weather','commercial','talk','music_block','station_id')),
    voices        TEXT    NOT NULL DEFAULT '[]',  -- JSON array of ElevenLabs voice IDs
    prompt        TEXT    NOT NULL DEFAULT '',
    data_sources  TEXT    NOT NULL DEFAULT '[]',  -- JSON subset of hotline_tips|song_requests
    cadence       TEXT,                            -- Director hint ('hourly','every_6_slots')
    duration_sec  INTEGER NOT NULL DEFAULT 180,
    music_mood    TEXT,
    enabled       INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    updated_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_shows_enabled ON shows(enabled);

-- music_tracks : hybrid library (Suno batch) + on-demand (ElevenLabs)
CREATE TABLE music_tracks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    source          TEXT    NOT NULL CHECK (source IN ('library','elevenlabs')),
    role            TEXT    NOT NULL DEFAULT 'track' CHECK (role IN
                      ('bed','jingle','station_id','track','stinger','fallback')),
    title           TEXT,
    mood            TEXT,
    genre           TEXT,
    tempo           TEXT,                          -- slow|mid|fast
    bpm             INTEGER,
    is_instrumental INTEGER NOT NULL DEFAULT 1 CHECK (is_instrumental IN (0,1)),
    duration_sec    INTEGER,
    path            TEXT,                          -- relative to MEDIA_DIR; NULL while generating
    prompt          TEXT,
    prompt_hash     TEXT,                          -- sha256(prompt+length+format) → dedup/cache key
    composition_log TEXT,                          -- JSON from compose_detailed
    status          TEXT    NOT NULL DEFAULT 'ready' CHECK (status IN
                      ('generating','ready','failed')),
    output_format   TEXT,                          -- e.g. mp3_44100_128
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_music_source ON music_tracks(source);
CREATE INDEX idx_music_role   ON music_tracks(role);
CREATE INDEX idx_music_mood   ON music_tracks(mood);
CREATE INDEX idx_music_status ON music_tracks(status);
CREATE INDEX idx_music_hash   ON music_tracks(prompt_hash);

-- tips
CREATE TABLE tips (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    topic            TEXT,
    text             TEXT    NOT NULL,
    caller_name      TEXT,
    conversation_id  TEXT,
    status           TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','used')),
    used_in_slot_id  INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_tips_status ON tips(status);
CREATE INDEX idx_tips_conv   ON tips(conversation_id);

-- song_requests
CREATE TABLE song_requests (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    description      TEXT    NOT NULL,
    title            TEXT,
    artist           TEXT,
    dedication       TEXT,
    caller_name      TEXT,
    is_explicit      INTEGER NOT NULL DEFAULT 0 CHECK (is_explicit IN (0,1)),
    conversation_id  TEXT,
    status           TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN
                       ('pending','matched','generated','aired')),
    music_track_id   INTEGER REFERENCES music_tracks(id) ON DELETE SET NULL,
    used_in_slot_id  INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    created_at       TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_songreq_status ON song_requests(status);
CREATE INDEX idx_songreq_conv   ON song_requests(conversation_id);

-- schedule_slots : the playout queue / clock wheel (ordered by seq, free-running)
CREATE TABLE schedule_slots (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    seq             REAL    NOT NULL,             -- monotonic order key (REAL → gap-inserts)
    show_id         INTEGER REFERENCES shows(id) ON DELETE SET NULL,
    intent          TEXT,                          -- Director's note on what this slot should do
    status          TEXT    NOT NULL DEFAULT 'planned' CHECK (status IN
                      ('planned','rendering','ready','aired','failed')),
    script          TEXT,                          -- generated script (with emotion tags)
    audio_path      TEXT,
    duration_sec    INTEGER,
    music_track_id  INTEGER REFERENCES music_tracks(id) ON DELETE SET NULL,
    composition_log TEXT,                          -- JSON: voices, mix params, music plan
    error           TEXT,
    render_attempts INTEGER NOT NULL DEFAULT 0,
    planned_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
    rendered_at     TEXT,
    aired_at        TEXT
);
CREATE UNIQUE INDEX idx_slots_seq    ON schedule_slots(seq);
CREATE INDEX        idx_slots_status ON schedule_slots(status);
CREATE INDEX        idx_slots_ready  ON schedule_slots(status, seq);  -- fast "next ready"

-- many-to-many audit: which tips/requests fed which slot
CREATE TABLE slot_tips (
    slot_id INTEGER NOT NULL REFERENCES schedule_slots(id) ON DELETE CASCADE,
    tip_id  INTEGER NOT NULL REFERENCES tips(id)           ON DELETE CASCADE,
    PRIMARY KEY (slot_id, tip_id)
);
CREATE TABLE slot_song_requests (
    slot_id         INTEGER NOT NULL REFERENCES schedule_slots(id) ON DELETE CASCADE,
    song_request_id INTEGER NOT NULL REFERENCES song_requests(id)  ON DELETE CASCADE,
    PRIMARY KEY (slot_id, song_request_id)
);

-- playout_state : singleton moving playhead (survives reloads)
CREATE TABLE playout_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    current_slot_id INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    current_seq     REAL,
    offset_sec      REAL    NOT NULL DEFAULT 0,
    is_fallback     INTEGER NOT NULL DEFAULT 0 CHECK (is_fallback IN (0,1)),
    playing         INTEGER NOT NULL DEFAULT 0 CHECK (playing IN (0,1)),
    started_at      TEXT,
    updated_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);

-- station_memory : singleton running-state doc (continuity)
CREATE TABLE station_memory (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    state       TEXT    NOT NULL DEFAULT '{}',
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE TABLE station_memory_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT    NOT NULL CHECK (kind IN ('aired','caller','note','request')),
    slot_id     INTEGER REFERENCES schedule_slots(id) ON DELETE SET NULL,
    summary     TEXT,
    data        TEXT    NOT NULL DEFAULT '{}',
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
);
CREATE INDEX idx_mem_events_kind ON station_memory_events(kind);

-- seed singletons (idempotent on fresh DB)
INSERT INTO station_context (id) VALUES (1);
INSERT INTO playout_state   (id) VALUES (1);
INSERT INTO station_memory  (id) VALUES (1);
```

---

## Environment variables

| Var | Purpose | Example |
|-----|---------|---------|
| `OPENROUTER_API_KEY` | OpenRouter key for all LLM calls | `sk-or-v1-…` |
| `OPENROUTER_BASE_URL` | OpenRouter API base | `https://openrouter.ai/api/v1` |
| `WRITER_MODEL` | LLM for script writing (locked) | `google/gemini-3.5-flash` |
| `DIRECTOR_MODEL` | LLM for Director/scheduling (locked) | `google/gemini-3.5-flash` |
| `ELEVENLABS_API_KEY` | TTS + Music + conversation analysis | `sk_…` |
| `ELEVENLABS_TTS_MODEL` | TTS model (emotion tags) | `eleven_v3` |
| `ELEVENLABS_MUSIC_MODEL` | Eleven Music model (v2 launched 2026-05-27) | `music_v2` |
| `ELEVENLABS_MUSIC_OUTPUT_FORMAT` | default music format | `mp3_44100_128` |
| `ELEVENLABS_AGENT_ID` | Conversational AI agent for hotline | `agent_…` |
| `ELEVENLABS_WEBHOOK_SECRET` | verify post-call webhook HMAC | `wsec_…` |
| `DATABASE_URL` | SQLite path | `sqlite:///./data/station.db` |
| `MEDIA_DIR` | root for slot audio/music/fallback | `./data/media` |
| `FFMPEG_PATH` | ffmpeg binary | `/opt/homebrew/bin/ffmpeg` |
| `FALLBACK_BED_PATH` | evergreen gap loop (rel MEDIA_DIR) | `fallback/bed_loop.mp3` |
| `RENDER_BUFFER_SECONDS` | ready audio kept ahead of playhead | `600` |
| `SCHEDULE_PLAN_AHEAD` | planned (un-rendered) slots at the tail | `12` |
| `RENDER_WORKER_ENABLED` | auto-start the render loop | `true` |
| `RENDER_CONCURRENCY` | slots rendered in parallel | `1` |
| `CORS_ORIGINS` | allowed frontend origins | `http://localhost:5180` |
| `API_PORT` | FastAPI port | `8090` |
| `VITE_API_BASE` | frontend → backend base | `http://localhost:8090` |
| `VITE_ELEVENLABS_AGENT_ID` | frontend agent id for `startSession()` | `agent_…` |

---

## Repo file tree

```
interactive-radiostation/
├── PLAN.md
├── docs/                      # this spec set
├── README.md
├── .env.example
├── .gitignore
│
├── backend/
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── data/                  # gitignored runtime data
│   │   ├── station.db
│   │   └── media/{slots,music,fallback}/
│   └── app/
│       ├── main.py            # FastAPI app, CORS, StaticFiles(/media), routers, startup
│       ├── config.py          # pydantic-settings: env vars
│       ├── db.py              # sqlite connection + PRAGMAs + session dep
│       ├── schema.sql         # the DDL (source of truth)
│       ├── init_db.py         # apply schema + seed singletons
│       ├── models.py          # pydantic DTOs
│       ├── enums.py
│       ├── routers/           # station_context, shows, director, slots, render,
│       │                      #   player, hotline, tips, song_requests, music, memory, health
│       ├── services/          # director, renderer, render_worker, playout, llm,
│       │                      #   elevenlabs_tts, elevenlabs_music, elevenlabs_convai,
│       │                      #   music_matcher, ffmpeg_mix, memory
│       └── tests/
│
├── scripts/
│   ├── seed_demo.py           # seed Owl Creek station context + the 6 shows + library beds
│   └── batch_music_import.py  # import Suno-batch tracks into music_tracks
│
└── frontend/
    ├── index.html · package.json · tsconfig.json · vite.config.ts
    ├── tailwind.config.ts · postcss.config.js · .env
    └── src/
        ├── main.tsx · App.tsx · index.css
        ├── api/{client.ts,types.ts}
        ├── hooks/{usePlayhead.ts,useRenderStatus.ts,useHotline.ts}
        ├── components/{Player,NowPlaying,ComingUp,BufferMeter,HotlineButton}.tsx
        │   └── admin/{StationContextForm,ShowList,ShowForm,ClockWheel,
        │              TipsPanel,SongRequestsPanel,MusicLibrary,MemoryEditor}.tsx
        └── pages/{PlayerPage,AdminPage}.tsx
```
