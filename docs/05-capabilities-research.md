# Verified Capability Research — ElevenLabs & OpenRouter

> Verified against official ElevenLabs and OpenRouter docs as of **June 2026**. Where an
> exact number couldn't be confirmed (per-second music credit cost, music generation
> wall-clock latency) it is flagged. Re-check API slugs/shapes before hardcoding.
>
> **Editor's note on models:** the research below recommends a Opus/Flash-Lite *split*,
> but the project has **locked `google/gemini-3.5-flash`** for both the writer and the
> Director (one model, simplest integration). The split recommendation is kept here as a
> documented **optional upgrade path** — route marquee shows to a stronger writer via
> `show.tier` if/when the prose needs it.

---

## 1. ElevenLabs Music API ("Eleven Music")

**Exists and is GA.** Paid-tier only. **Music v2 launched 2026-05-27** — better
vocals/instrumentation/arrangement, multilingual gains, mid-track genre switching, and
section-level inpainting (regenerate one section without touching the rest); trained only
on licensed data and cleared for commercial use. Pricing was cut up to 50% (ElevenAPI).
Use `model_id="music_v2"`; the public compose API-reference enum still lists `music_v1`
(docs lagging the release), so keep `music_v1` as a fallback if the API rejects v2.

- **REST:** `POST https://api.elevenlabs.io/v1/music` → returns a **binary audio stream**
  (200), not JSON. Streaming variant `POST .../music/stream` (lower time-to-first-byte);
  detailed variant `POST .../music/detailed` returns audio **plus** the composition plan.
- **Python SDK:** `pip install elevenlabs`; `client.music.compose(...)` /
  `compose_detailed(...)` / streaming form — returns an **iterator of audio byte chunks**.

**Request params:** `prompt` (free text; **mutually exclusive** with `composition_plan`),
`composition_plan` (structured sections, 3s–2min each), `music_length_ms` (**3000–600000**;
prompt-only), `model_id` (default `music_v1`), `force_instrumental` (default false),
`seed`, `respect_sections_durations`, `sign_with_c2pa`. **`output_format`** is a **query
param** (`codec_samplerate_bitrate`): `mp3_22050_32`, `mp3_44100_128`,
`mp3_44100_192` (Creator+), `pcm_44100`/`pcm_48000` (Pro+), `opus_48000_64`, etc.

- **Latency:** stream endpoint exists "for real-time playback / interactive tools," but no
  concrete ms figure is published — treat a full track as a multi-second async job. *(unverified)*
- **Pricing:** credit-based, bundled into subscription tiers (~11–4,800 generation-min/mo
  by tier); exact credits-per-second **not publicly itemized** — confirm in-account. *(unverified)*
- **Max length:** 10 min. **Quality:** up to 44.1 kHz studio-grade.

```python
from elevenlabs import ElevenLabs
client = ElevenLabs(api_key="YOUR_KEY")
audio = client.music.compose(
    prompt="slow, dread-soaked jazz; brushed drums, vibraphone, tremolo guitar, "
           "late-night small-town unease",
    music_length_ms=45000, output_format="mp3_44100_128", force_instrumental=True)
with open("bumper.mp3", "wb") as f:
    for chunk in audio: f.write(chunk)
```

For the station: prefer `compose_detailed()` (logs the composition plan) or the stream
method if you want to begin airing before generation completes.

---

## 2. ElevenLabs Conversational AI / Agents ("ElevenAgents") — in-browser WebRTC + structured data

### In-browser voice agent
- **SDK:** `npm i @elevenlabs/react` (platform now branded **ElevenAgents**; legacy package
  `@11labs/react`).
- Wrap a subtree in `<ConversationProvider>`; use `useConversation()` (combined) or granular
  hooks. Start a session with the dashboard agent ID:
  ```tsx
  const { startSession, endSession } = useConversationControls();
  await startSession({ agentId: "agent_xxx", userId: "optional" });
  ```
- **Transport auto-selected:** voice → **WebRTC**, text-only → WebSocket (override via
  `connectionType`). The agent (LLM, voice, system prompt, first message, tools) is configured
  **server-side** in the dashboard; the browser supplies `agentId` + client-tool
  implementations + optional overrides. Requires explicit **mic permission** before `startSession`.

### Getting STRUCTURED data out — three complementary mechanisms

**(a) Data Collection** *(recommended for tip/song-request extraction).* Configure
data-collection items on the agent: an **identifier** (`song_request`, `caller_name`,
`tip_summary`), a **type** (String | Boolean | Integer | Number), and a **description** (the
extraction instruction). After the call an LLM extracts these from the transcript. Limit 25
items/agent (40 Trial/Enterprise). Cleanest way to turn a free-form call into a typed record.

**(b) Post-call webhook** *(durable server delivery).* Enable the `post_call_transcription`
webhook → ElevenLabs POSTs when analysis completes:
```jsonc
{ "type": "post_call_transcription", "event_timestamp": <unix>,
  "data": { "transcript": [ {role, message, ...} ],
            "analysis": { "data_collection_results": { /* typed fields */ },
                          "transcript_summary": "...", "call_successful": ... },
            "metadata": { duration, cost, ... } } }
```
Verify the `elevenlabs-signature` header with the SDK's `construct_event(rawBody, sig, secret)`
(Py) / `constructEvent(...)` (JS) — checks HMAC + timestamp and parses JSON. Other webhook
types: `post_call_audio` (base64 MP3), `call_initiation_failure`.

**(c) Client tools** *(real-time, in-browser).* Define functions in
`useConversation({ clientTools: {...} })` (names must match the dashboard tool config). The
agent invokes them mid-call — e.g. `addSongRequest({title, artist})` to push a request into
the UI/queue instantly. Enable **"Wait for response"** if the agent should consume the return.

**(d) Pull via REST** — `GET /v1/convai/conversations/{conversation_id}` returns the same
transcript + `analysis.data_collection_results` (use if you don't run a webhook listener).

**Recommended station pattern:** data-collection items for the typed record → a **client
tool** for instant on-air UI updates → durable **signed post-call webhook** (or poll the GET
endpoint). Merge on `conversation_id`.

---

## 3. OpenRouter model recommendations (reference only — project locked `google/gemini-3.5-flash`)

- **Creative script writing:** `anthropic/claude-opus-4.8` ($5/$25 per M, 1M ctx) — strongest
  "feels written, not assembled" dialogue; 1M context holds the whole bible + memory for
  emergent continuity. Cheaper Claude: `anthropic/claude-sonnet-4.6` ($3/$15). Non-Claude:
  `google/gemini-3-pro` tops the creative leaderboard (A/B-test). Speed: `claude-opus-4.8-fast`
  (2× price, same quality).
- **Cheap/fast Director:** `google/gemini-2.5-flash-lite` ($0.10/$0.40, 1M ctx). Step-up:
  `google/gemini-2.5-flash` ($0.30/$2.50). Anthropic-family: `anthropic/claude-haiku-4.5` ($1/$5).

The recommended split (`opus-4.8` writing + `gemini-2.5-flash-lite` Director) is ~50× cheaper
per token on routing-heavy work — kept as the documented upgrade path off the locked single model.

---

## Sources

ElevenLabs Music: [compose](https://elevenlabs.io/docs/api-reference/music/compose) ·
[music-api](https://elevenlabs.io/music-api) ·
[quickstart](https://elevenlabs.io/docs/cookbooks/music/quickstart) ·
[stream](https://elevenlabs.io/docs/api-reference/music/stream) ·
[python SDK](https://github.com/elevenlabs/elevenlabs-python)

ElevenAgents: [React SDK](https://elevenlabs.io/docs/eleven-agents/libraries/react) ·
[@elevenlabs/react](https://www.npmjs.com/package/@elevenlabs/react) ·
[client tools](https://elevenlabs.io/docs/conversational-ai/customization/tools/client-tools) ·
[post-call webhooks](https://elevenlabs.io/docs/eleven-agents/workflows/post-call-webhooks) ·
[data collection](https://elevenlabs.io/docs/eleven-agents/customization/agent-analysis/data-collection) ·
[get conversation](https://elevenlabs.io/docs/api-reference/conversations/get)

OpenRouter: [opus-4.8](https://openrouter.ai/anthropic/claude-opus-4.8) ·
[sonnet-4.6](https://openrouter.ai/anthropic/claude-sonnet-4.6) ·
[haiku-4.5](https://openrouter.ai/anthropic/claude-haiku-4.5) ·
[gemini-2.5-flash-lite](https://openrouter.ai/google/gemini-2.5-flash-lite) ·
[gemini-2.5-flash](https://openrouter.ai/google/gemini-2.5-flash) ·
[roleplay collection](https://openrouter.ai/collections/roleplay)
