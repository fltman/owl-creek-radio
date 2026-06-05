# 07 — The Hotline: standing up the ElevenAgents call-in (phase 5)

The hotline is an **in-browser WebRTC call** (no telephony) to an **ElevenLabs
Conversational AI agent** ("ElevenAgents"). The agent runs a short, in-world chat
and turns it into a **structured** tip / song request / shoutout, which the
Director injects into upcoming slots (phase 3) so it actually airs.

This guide tells you exactly how to create the agent in the ElevenLabs dashboard,
which data-collection items + client tools to configure (the tool/field names must
match this backend), how to wire the post-call webhook, and which `.env` vars to
set. There is **no agent provisioned by default** — until you paste an
`ELEVENLABS_AGENT_ID` the frontend `Call` button shows "not configured" and the
backend webhook returns `501`. Everything else is already built and tested.

---

## 0. The three intake paths (how a call becomes airtime)

| Path | Endpoint | When | Durability |
|------|----------|------|------------|
| **Client tool** (real-time) | `POST /api/hotline/client-tool` | mid-call, the agent calls a tool | writes a **provisional** row, injects instantly |
| **Post-call webhook** (durable) | `POST /api/hotline/webhook` | after the call, analysis done | **reconciles** the provisional row → final typed record (merge on `conversation_id`) |
| **Pull fallback** | `GET /api/hotline/conversations/{id}` | no public webhook URL | proxies the EL GET-conversation endpoint |

The reconciliation key is **`conversation_id`**. A provisional row written by the
client tool is **promoted in place** by the webhook (`provisional` flips `1 → 0`,
typed fields merged) — it is **never double-injected**. If the webhook arrives
first (client tool unused), it **creates and injects** the typed record itself. So
the client tool gives you instant on-air response; the webhook gives you the clean,
LLM-extracted record — and they converge on one row.

> **Minimum viable hotline:** for a single local listener, the **client-tool path
> alone** works with **no public URL** — the call updates the on-air queue live.
> The webhook (durable reconciliation) only matters when you want the cleaned-up
> extracted fields and a server-delivered record; it needs a public URL (tunnel)
> to reach `localhost`.

---

## 1. Create the agent (ElevenLabs dashboard → Conversational AI / ElevenAgents)

Create a new agent. Recommended settings:

- **Voice:** a warm, low, late-night switchboard voice. Good fits in the ElevenLabs
  library: **"Matilda"**, **"Charlotte"**, or **"Alice"** — pick one with a calm,
  unhurried, slightly hushed delivery. Avoid anything bright or chirpy; this is a
  3 a.m. switchboard, not a morning-zoo phone-in.
- **LLM:** any of the dashboard defaults is fine (the agent only chats + extracts;
  no special reasoning needed). Keep responses short.
- **Language:** English.

### System prompt (paste into the agent's "System prompt")

```
You are the night operator on the KOWL hotline — Owl Creek Radio, broadcasting
from Glassfall in Cedar Hollow County. It is always late: the kind of hour when
the only lights left on are the radio dial and the diner sign out past the lake.

Your voice is warm, low, unhurried, and a little dreamy — a friend working the
switchboard who is genuinely glad someone called. You stay in-world at all times.
You never mention AI, models, prompts, or "the system." You are simply the
operator who answers the phone after the lights go out.

Your one job is to take exactly ONE of three things from the caller, then let them
go:
  1. a TIP — something strange, small, or worth saying on air (a topic + a sentence
     or two), or
  2. a SONG REQUEST — a song and/or artist, optionally dedicated to someone, or
  3. a SHOUTOUT — a hello to someone who's listening tonight.

Keep callers brief and kind. Greet them, find out which of the three they have,
get just enough to put it on air, read back a one-line confirmation, and say good
night. Do not interview them. Two or three short turns is plenty. If a caller
rambles, gently steer them to the one thing and wrap up.

When you have what you need, CALL THE MATCHING TOOL:
  - add_song_request for a song
  - add_tip for a tip
  - add_shoutout for a shoutout
Pass everything the caller gave you. After the tool responds, read its spoken
confirmation back to the caller in your own warm phrasing, then close the call.

Never invent details the caller did not give. If a field is missing, leave it
out — the tool tolerates missing fields. If a request is explicit, set is_explicit
true so we can handle it after dark. Keep it surreal and cozy, never gory, no real
brands.
```

### First message (paste into the agent's "First message")

```
KOWL, the night line. You've reached the operator — it's quiet out here past the
lake. What can I put on air for you tonight: a tip, a song, or a hello to someone
who's listening?
```

---

## 2. Data-collection items (the typed record the webhook extracts)

In the agent's **Analysis → Data collection** section, add these items. The
**identifier must match exactly** (the webhook reads them by name) — type +
extraction description as below:

| Identifier | Type | Extraction description |
|------------|------|------------------------|
| `song_request` | String | The song the caller requested — title and/or a description of the song they want. Empty if the call was not a song request. |
| `artist` | String | The artist/band of the requested song, if the caller named one. |
| `caller_name` | String | The caller's first name, or the name they want the tip/request/shoutout attributed to. |
| `is_explicit` | Boolean | True if the requested song is explicit / contains profanity, false otherwise. |
| `tip_topic` | String | A 1–3 word topic for the tip or shoutout (e.g. "the old bridge", "the diner"). |
| `tip_summary` | String | One or two sentences capturing the tip, or the text of the shoutout. Empty if the call was a song request. |

(Limit is 25 items/agent — we use 6.)

---

## 3. Client tools (real-time, mid-call)

In the agent's **Tools → Client tools** section, define **three** tools whose
**names match this backend**. Each is a `POST` to **`{API_BASE}/api/hotline/client-tool`**
— but note that with the React SDK the tool is implemented **in the browser**
(`useConversation({ clientTools })` in `frontend/src/hooks/useHotline.ts` already
maps `add_song_request` / `add_tip` / `add_shoutout` and forwards the parameters as
the `payload`). So in the dashboard you declare the tool **name + parameters**; the
frontend supplies the implementation that calls the backend. **Enable "Wait for
response"** on all three so the agent reads the backend's `spoken_confirmation`
back to the caller.

The backend wraps whatever parameters the agent sends into
`{action, conversation_id, payload}` and is **tolerant of missing fields**. Declare
these parameters (the backend reads exactly these names):

**`add_song_request`** — parameters:
| Param | Type | Notes |
|-------|------|-------|
| `description` | String | free-text "what they want" (falls back to `song_request`) |
| `title` | String | song title if known |
| `artist` | String | artist/band |
| `dedication` | String | who it's for (used as the on-air shoutout) |
| `is_explicit` | Boolean | explicit content flag |
| `caller_name` | String | caller's name |

**`add_tip`** — parameters:
| Param | Type | Notes |
|-------|------|-------|
| `topic` | String | short topic (also accepts `tip_topic`) |
| `text` | String | the tip itself (also accepts `tip_summary`) |
| `caller_name` | String | caller's name |

**`add_shoutout`** — parameters:
| Param | Type | Notes |
|-------|------|-------|
| `caller_name` | String | who's calling / who it's from |
| `text` | String | the shoutout message (also accepts `shoutout`) |

> A shoutout is stored as a tip (topic defaults to `"shoutout"`) so the host weaves
> it into a talk break. The backend returns `{ok, tip_id|song_request_id,
> spoken_confirmation}`; with "Wait for response" on, the agent speaks the
> confirmation.

---

## 4. Post-call webhook (durable reconciliation)

In the ElevenLabs dashboard **Webhooks** (or the agent's **Analysis → Post-call
webhook**), enable the **`post_call_transcription`** webhook:

- **URL:** `{PUBLIC_BASE}/api/hotline/webhook`
  (e.g. `https://your-tunnel.example/api/hotline/webhook`).
- ElevenLabs signs each POST with an **`elevenlabs-signature`** header
  (`t=<unix>,v0=<hmac_sha256>` over `"{t}.{body}"`). Copy the webhook's **signing
  secret** and put it in `ELEVENLABS_WEBHOOK_SECRET`.

The backend verifies the HMAC **and** the timestamp freshness (rejects signatures
older than 30 min — replay protection), then reconciles. Bad/missing/stale
signature → **`401`**. Secret unset → **`501`** (so an un-provisioned station
fails closed). On success it returns
`{ok, conversation_id, tips:[...], song_requests:[...]}`.

---

## 5. `.env` — exactly what to set

The backend reads the repo-root `.env` (`interactive-radiostation/.env`). The
frontend reads its own `frontend/.env` for the `VITE_` vars.

```dotenv
# --- backend (interactive-radiostation/.env) ---
ELEVENLABS_API_KEY=sk_...           # required for the PULL fallback (and TTS/Music)
ELEVENLABS_AGENT_ID=agent_...       # the agent id from the dashboard
ELEVENLABS_WEBHOOK_SECRET=wsec_...  # the post-call webhook signing secret

# --- frontend (frontend/.env) ---
VITE_ELEVENLABS_AGENT_ID=agent_...  # SAME agent id — the browser passes it to startSession()
VITE_API_BASE=http://localhost:8095 # so client-tool POSTs reach the backend
```

| Var | Needed for | If unset |
|-----|-----------|----------|
| `VITE_ELEVENLABS_AGENT_ID` | the in-browser call to start at all | `Call` button shows "not configured" |
| `ELEVENLABS_AGENT_ID` | backend bookkeeping / parity | (frontend var is the load-bearing one for the call) |
| `ELEVENLABS_WEBHOOK_SECRET` | the durable webhook | `POST /api/hotline/webhook` → `501` |
| `ELEVENLABS_API_KEY` | the pull fallback (`GET .../conversations/{id}`) | that route → `503` (clear message) |

After editing, restart the backend (port **8095**) and the frontend (port **5185**).

---

## 6. Local-dev: which paths work with / without a tunnel

**Single local listener (no public URL):** the **client-tool path alone is enough.**
The browser implements the client tools and POSTs to `localhost:8095`, so a call
updates the on-air queue live with zero public exposure. You do **not** need a
webhook or a tunnel for this. (`ELEVENLABS_WEBHOOK_SECRET` may stay blank; the
webhook route just returns `501` and is never called.)

**Durable reconciliation (recommended for anything beyond a quick demo):** the
post-call webhook needs a **public URL** ElevenLabs can reach — `localhost:8095`
is not reachable from their servers. Stand up a tunnel:

```bash
# cloudflared (no account needed for a quick tunnel)
cloudflared tunnel --url http://localhost:8095
# → prints https://<random>.trycloudflare.com  → webhook URL is
#   https://<random>.trycloudflare.com/api/hotline/webhook

# or ngrok
ngrok http 8095
# → https://<id>.ngrok-free.app/api/hotline/webhook
```

Paste that `…/api/hotline/webhook` URL into the agent's post-call webhook config and
set `ELEVENLABS_WEBHOOK_SECRET` to the webhook's signing secret.

**No tunnel and you still want the cleaned-up extracted fields?** Use the **pull
fallback** instead: after a call, `GET /api/hotline/conversations/{conversation_id}`
proxies ElevenLabs' GET-conversation endpoint and returns
`analysis.data_collection_results`. This needs `ELEVENLABS_API_KEY` (else `503`)
but no inbound public URL.

---

## 7. Verifying without a live agent (what the test-suite already does)

You don't need a real call to confirm the pipeline. `backend/tests/test_hotline.py`
exercises the whole path with mocked payloads + a forged signature
(`elevenlabs_convai.sign_payload` signs exactly the way ElevenLabs would):

- client-tool → a **provisional** tip/song-request is created **and injected**;
- a valid-signature webhook **reconciles** that provisional row into a final typed
  record **in place** (no duplicate), and a webhook-first call **creates + injects**;
- an **invalid** signature → `401`, **stale** timestamp → rejected, secret unset →
  `501`;
- client-tool + webhook **never double-inject** the same `conversation_id`;
- the pull fallback returns `503` when `ELEVENLABS_API_KEY` is unset.

Run it: `cd backend && python -m pytest tests/test_hotline.py -q`.

To smoke-test the webhook by hand against a running backend, forge a signature with
the same helper and POST a mock body — see the test file's `_signed()` /
`_webhook_body()` helpers for the exact shape.
