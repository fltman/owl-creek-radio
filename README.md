# Owl Creek Radio (KOWL 99.3)

[![Support me on Patreon](https://img.shields.io/badge/Patreon-Support%20my%20work-FF424D?style=flat&logo=patreon&logoColor=white)](https://www.patreon.com/AndersBjarby)

A personal, single-listener AI radio station that runs in your browser. It broadcasts
from a clapboard cabin at the dead end of Lantern Road, just outside **Glassfall** — a
logging town of 5,142 souls folded into the old-growth firs of Cedar Hollow County, in
the rain shadow of the Pacific Northwest. The fog comes up the valley every evening and
doesn't lift until morning. KOWL is *damn-fine-coffee comfort laced with a low hum of
dread* — cozy like a lit window in the dark, and the dark is paying attention. An AI
program director keeps a rolling, free-running schedule and renders each program on the
fly (voices, music beds, jingles) ahead of a moving playhead; an in-browser call-in
hotline lets you leave tips and request songs that later surface, by name, inside the
shows. Audience: one (you). *The signal that keeps you company after the lights go out.*

## Architecture in brief

It's a **simulated-live playout engine**: a single playhead is always moving, and an LLM
generates content *ahead* of it into a buffer — like a real radio automation system, but
the automation is the AI. Time is **free-running**: there is no wall clock, only a
monotonic order key (`schedule_slots.seq`); the Director just keeps choosing the next slot
forever, and the browser drains the queue from the head.

```
Station Context ─► Program Director ─► rolling schedule (clock wheel)
                                            │
        Segment Renderer ◄──────────────────┘
          1. LLM writes the script (tips/requests + station memory)
          2. ElevenLabs TTS renders the voice(s)
          3. music: library-first, ElevenLabs Music on demand
          4. ffmpeg mixes voiceover + ducked bed + jingle → one normalized file
                                            │
        Playout Queue (buffers ~10 min ahead; fallback bed so it never gaps)
                                            │
        Player (browser) ─► drains the queue; shows "now playing" + "coming up"
                                            ▲
        Hotline (in-browser ElevenLabs agent) ─► tips & song requests ─► DB ─► Renderer
```

- **Frontend:** React + Vite + TypeScript + Tailwind (player, now-playing/coming-up,
  hotline call button, admin for station context + shows). Serves on **port 5185**.
- **Backend:** FastAPI (Python) — Director, Renderer, queue, hotline intake. **Port 8095**.
- **DB:** SQLite (single user). **Audio:** ffmpeg for mixing/ducking.
- **AI:** OpenRouter `google/gemini-3.5-flash` (both writer and Director); ElevenLabs
  `eleven_v3` (TTS) and `music_v2` (Music); ElevenLabs Conversational AI for the hotline.

Full design and the build-ready specs:

- [`PLAN.md`](./PLAN.md) — overview and the locked decisions.
- [`docs/01-station-bible.md`](./docs/01-station-bible.md) — station identity + the 6 shows.
- [`docs/02-api-and-data-model.md`](./docs/02-api-and-data-model.md) — REST contract, the complete SQLite schema, env vars, repo file tree.
- [`docs/03-scheduler.md`](./docs/03-scheduler.md) — the free-running Program Director algorithm.
- [`docs/04-renderer.md`](./docs/04-renderer.md) — render pipeline + verified ffmpeg commands.
- [`docs/05-capabilities-research.md`](./docs/05-capabilities-research.md) — verified ElevenLabs / OpenRouter findings.

## Prerequisites

- **Python 3.11+**
- **Node 20+**
- **ffmpeg** (verified against 8.0.1; on macOS via Homebrew at `/opt/homebrew/bin/ffmpeg`)

## Configuration (`.env`)

Copy the template and fill in real values (`.env` is gitignored):

```bash
cp .env.example .env
```

Then set at minimum your `OPENROUTER_API_KEY` and `ELEVENLABS_API_KEY`. Notes:

- **ElevenLabs Music (`music_v2`) requires a paid ElevenLabs tier.** Without it, on-demand
  music generation will fail; routine playout still works from the pre-built library.
- **The hotline needs an ElevenAgents (Conversational AI) agent id.** Set
  `ELEVENLABS_AGENT_ID` / `ELEVENLABS_WEBHOOK_SECRET` (backend) and
  `VITE_ELEVENLABS_AGENT_ID` (frontend). Without it the rest of the station runs; only the
  Call button is inert.
- `FFMPEG_PATH` defaults to `/opt/homebrew/bin/ffmpeg`; adjust if yours lives elsewhere.

## Setup & run

Run the backend and the frontend in **two separate terminals**.

### Backend (FastAPI, port 8095)

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m app.init_db                 # apply schema + seed singletons
python ../scripts/seed_demo.py        # seed Owl Creek context + the 6 shows + library beds
uvicorn app.main:app --reload --port 8095
```

### Frontend (Vite dev server, port 5185)

```bash
cd frontend
npm install
npm run dev                           # serves on http://localhost:5185
```

Open <http://localhost:5185> — the player drains the queue and shows now-playing /
coming-up; the admin view edits the station context and shows.

## Make targets

For convenience (see [`Makefile`](./Makefile)):

| Target | Does |
|--------|------|
| `make install` | backend venv + pip install, and frontend `npm install` |
| `make db` | init the database + seed the demo (Owl Creek context, 6 shows, beds) |
| `make backend` | run the FastAPI server (uvicorn, port 8095) |
| `make frontend` | run the Vite dev server (port 5185) |
| `make dev` | reminder to run `make backend` and `make frontend` in two terminals |
