# Segment Renderer + Audio Mixing Pipeline

> **Every `ffmpeg` command below was executed and verified on ffmpeg 8.0.1** (the build
> on this machine, with `loudnorm`, `sidechaincompress`, `aloop`, `apad`, `acrossfade`,
> `afade`). API shapes are from the verified capability research
> ([05-capabilities-research](./05-capabilities-research.md)).

A **planned slot** becomes **one normalized, playable file** (`audio_path`, status
`ready`) through four async stages, run ahead of the playhead, oldest-planned-first.

```
planned slot ──► (1) SCRIPT   LLM via OpenRouter      → structured dialogue JSON
             ──► (2) VOICE    ElevenLabs TTS          → one WAV per utterance
             ──► (3) MUSIC    library-first / EL Music→ bed.wav + jingle.wav
             ──► (4) MIX      ffmpeg                  → segment_final.mp3 (EBU R128)
                                                        + always: gap-fallback bed
```

Working dir per render: `render/<slot_id>/`. Intermediates are WAV
(`pcm_s16le`, **48 kHz, stereo** — the canonical intermediate format; resample every
external asset to it on ingest so no mix step negotiates format — same discipline as
the FFmpeg A/V-sync rule).

---

## Stage 1 — Script generation (OpenRouter)

### 1.1 Prompt assembly — four ordered blocks (separate message turns → cache the stable prefix)

| Block | Role | Source | Caching |
|---|---|---|---|
| **A. Station context** | `system` | `station_context` singleton | stable → cache prefix |
| **B. Show prompt** | `system` | `shows.prompt` + type + target duration + cast | stable per show → cache |
| **C. Tips/requests** | `user` | selected `tips` + `song_requests` (§1.3) | volatile |
| **D. Station memory** | `user` | recent callers, running jokes, last-N segment recaps, pending threads | volatile |

```python
# renderer/script.py
OPENROUTER = "https://openrouter.ai/api/v1/chat/completions"
MODEL = "google/gemini-3.5-flash"   # locked (writer + Director). Optional tonal upgrade
# for marquee shows: route show.tier == "marquee" → "anthropic/claude-opus-4.8".

def build_messages(station_ctx, show, tips, memory_digest):
    cast = "\n".join(f"- {v['name']}: {v['persona']}" for v in show["voices"])
    return [
        {"role": "system", "content": station_ctx["document"],
         "cache_control": {"type": "ephemeral"}},
        {"role": "system", "content":
            f"SHOW: {show['name']} ({show['type']})\n"
            f"TARGET LENGTH: ~{show['duration']}s of spoken audio.\n"
            f"CAST (use ONLY these speakers):\n{cast}\n\n"
            f"FORMAT/TONE:\n{show['prompt']}",
         "cache_control": {"type": "ephemeral"}},
        {"role": "user", "content":
            "LISTENER INPUT you may weave in (ignore irrelevant items, never invent):\n"
            + json.dumps(tips, ensure_ascii=False, indent=2)},
        {"role": "user", "content":
            "STATION MEMORY (continuity — reference these where natural):\n"
            + memory_digest + "\n\n" + OUTPUT_CONTRACT},
    ]
```

### 1.2 Multi-speaker dialogue representation

The model returns a **typed dialogue script**: an ordered list of utterances, each bound
to one cast speaker, each carrying inline ElevenLabs emotion tags. Music/jingle cues are
first-class items on the same timeline so the mixer knows where the bed and stinger go.

```python
OUTPUT_CONTRACT = """
Return ONLY valid JSON, no markdown fence:
{
  "segment_title": "string",
  "music": {
    "bed":   { "mood": "dread-soaked twin-peaks jazz", "tempo": "slow", "request_id": null },
    "jingle": "station_id_eerie"          // library tag, or null
  },
  "timeline": [
    { "kind": "speech", "speaker": "Dale", "emotion": "[hushed]",
      "text": "[hushed] It's 3am in the pines, and the coffee's gone cold again." },
    { "kind": "speech", "speaker": "Margaret", "emotion": "[warm]",
      "text": "[warm] The log heard something by the lake tonight, Dale." },
    { "kind": "music_solo", "seconds": 4 }   // instrumental breathing room
  ]
}
"""
```

- **One utterance = one TTS call** to the speaker's voice ID. Timeline order = playback order.
- **Emotion tags stay in `text`** — `[hushed]`, `[warm]` etc. control `eleven_v3` delivery
  and must survive into the TTS payload. The separate `emotion` field is logging/QA only.
- A **narrator** speaker is part of the cast for radio (verbalize the visual; never write
  audio like TV).
- `music_solo` items become silent gaps in the voiceover where the bed plays alone (no
  ducking) — the mixer reads them to time the bed swell.

### 1.3 Tip/request selection (cheap pre-filter)

Don't dump the whole `tips` table into context. Pre-filter cheaply (the Director model)
and pass only survivors: pull unused tips whose topic overlaps the show, plus pending song
requests if `data_sources` includes them; one cheap call ranks/dedupes → top ~5 into Block
C. After airing: mark `tips.used_in_slot_id`, advance `song_requests.status`.

---

## Stage 2 — Voice (ElevenLabs TTS per speaker)

One call per `speech` item, with that speaker's voice ID, `eleven_v3` so inline tags are
honored.

```python
# renderer/voice.py
def render_utterance(item, voice_id, out_path):
    audio = client.text_to_speech.convert(
        voice_id=voice_id, model_id="eleven_v3",
        text=item["text"],                       # tags kept inline, by design
        output_format="pcm_44100",               # PCM → no MP3 recompress in mix
        voice_settings={"stability": 0.4, "similarity_boost": 0.8},
    )
    with open(out_path, "wb") as f:
        for chunk in audio: f.write(chunk)
```

Each utterance → `vo_000.wav`, `vo_001.wav`, …; then resample to canonical 48 kHz stereo
and concat *with small inter-line gaps and the `music_solo` pauses* into one
`voiceover.wav`. Building the VO track separately keeps the mix graph simple and lets you
regenerate one bad line without re-rendering the whole segment.

```bash
ffmpeg -hide_banner -loglevel error \
  -i vo_000.wav -i vo_001.wav \
  -filter_complex "\
    [0:a]aresample=48000,aformat=channel_layouts=stereo,apad=pad_dur=0.25[a0]; \
    [1:a]aresample=48000,aformat=channel_layouts=stereo,apad=pad_dur=0.25[a1]; \
    [a0][a1]concat=n=2:v=0:a=1[vo]" \
  -map "[vo]" -ar 48000 -ac 2 -c:a pcm_s16le voiceover.wav
```

---

## Stage 3 — Music (library-first, EL Music on demand)

```
need a bed/jingle for this slot
1. song_request maps to an existing library track?  ── yes ──► use it (0 cost, 0 latency)
2. library has a track matching {mood, genre, tempo}? ── yes ──► use it
3. ElevenLabs Music compose() ──► save to library, tag, reuse forever
```

Routine playout **always** resolves at step 1–2. EL Music (step 3) is reserved for a
specific song request or a "give me something new" moment, and is **queued for a later
music block**, never blocking the current render.

```python
# renderer/music.py
def compose_bed(prompt, seconds, out_path):
    audio = client.music.compose_detailed(           # _detailed → logs composition plan
        prompt=prompt, music_length_ms=int(seconds * 1000),   # 3000–600000 valid range
        model_id="music_v2",                         # v2 (2026-05-27); fall back to music_v1 if rejected
        output_format="mp3_44100_128", force_instrumental=True)
    with open(out_path, "wb") as f:
        for chunk in audio.audio: f.write(chunk)
    return audio                                     # contains composition_plan to store
```

**Tagging + caching:** every track is a `music_tracks` row plus a content-addressed file.
Cache key = `prompt_hash = sha256(normalized prompt + length + format)`; before calling EL
Music, look up the hash and reuse if present — every paid generation becomes a permanent
library asset. Library query for steps 1–2 is a plain SQL filter on `role` + mood/genre/
tempo with random tie-break (so the same news bed isn't used every hour). Beds shorter than
the talk body are looped seamlessly (§4); jingles/IDs are short pre-normalized one-shots.

---

## Stage 4 — ffmpeg mix (ducking + EBU R128)

Goal: **jingle → voiceover over a ducked, looping bed → bed tail-out**, output as **one
EBU R128–normalized file**, with a **gap-fallback bed** always produced as a safety asset.

### 4.1 Dynamic ducking via sidechain compressor (verified)

The bed is compressed *keyed by the voiceover*: when the host speaks the bed dips; in
`music_solo` gaps it swells back.

```bash
ffmpeg -hide_banner -loglevel error \
  -i bed.wav -i voiceover.wav \
  -filter_complex "\
    [1:a]apad,atrim=0:12[vkey]; \
    [0:a][vkey]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=400:makeup=1[duck]; \
    [duck]volume=0.35[bedduck]; \
    [bedduck][vkey]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mix]" \
  -map "[mix]" -ar 48000 -ac 2 ducked.wav
```

- `threshold=0.05 ratio=8` — bed drops hard the moment speech crosses the key threshold.
- `attack=20 release=400` (ms) — fast duck-in, gentle recovery (no per-word pumping).
- `volume=0.35` sets resting bed level under program (eerie station wants the bed a touch
  more present).
- `amix … normalize=0` — **must** disable amix auto-normalize, else it halves input gain.

### 4.2 Full single-pass assembly (verified — correct 9.5s segment)

Delays the VO so the jingle plays first, loops the bed to cover the body, ducks it, mixes,
prepends the jingle, loudnorm-normalizes.

```bash
ffmpeg -hide_banner -loglevel error \
  -i jingle.wav -i bed.wav -i voiceover.wav \
  -filter_complex "\
    [2:a]adelay=500|500,apad[vo];                           \
    [vo]asplit[vo_mix][vo_key];                             \
    [1:a]aloop=loop=-1:size=2e9,atrim=0:8,volume=0.4[bedlong]; \
    [bedlong][vo_key]sidechaincompress=threshold=0.05:ratio=8:attack=15:release=350[bedduck]; \
    [bedduck][vo_mix]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[body]; \
    [0:a]volume=0.9[jin];                                   \
    [jin][body]concat=n=2:v=0:a=1[seg];                     \
    [seg]loudnorm=I=-16:TP=-1.5:LRA=11[out]"                \
  -map "[out]" -ar 48000 -ac 2 -c:a pcm_s16le segment.wav
```

(`aloop … atrim=0:8` seamlessly loops a short bed to cover the body — replace `8` with the
computed body length: VO duration + 0.5s lead-in + tail. `adelay` = jingle bleed before the
host. `concat` puts the jingle in front as a cold open.)

### 4.3 Loudness normalization — EBU R128, two-pass in production (both passes verified)

**Pass 1 — measure (parse JSON from stderr):**
```bash
ffmpeg -hide_banner -i segment.wav \
  -af loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json -f null - 2>&1 | sed -n '/{/,/}/p'
```
**Pass 2 — apply measured values, encode final MP3:**
```bash
ffmpeg -hide_banner -loglevel error -i segment.wav \
  -af "loudnorm=I=-16:TP=-1.5:LRA=11:\
measured_I=-16.69:measured_TP=-12.20:measured_LRA=3.10:\
measured_thresh=-26.69:offset=0.45:linear=true:print_format=summary" \
  -ar 48000 -ac 2 -c:a libmp3lame -b:a 192k segment_final.mp3
```

- **Target `I=-16 LUFS, TP=-1.5 dBTP, LRA=11`** — de-facto standard for streamed/headphone
  spoken+music. **Use the same target for every segment, jingle, and the fallback bed** —
  that's what keeps the whole station at one consistent loudness with no jumps.
- `linear=true` applies a single linear gain (reproducible, no extra squashing).
- Final encode `libmp3lame -b:a 192k`; pick one sample rate station-wide (48 kHz here).

### 4.4 Gap-fallback bed (the never-gap safety asset, verified — 20s loop)

```bash
ffmpeg -hide_banner -loglevel error -stream_loop -1 -i bed.wav -t 20 \
  -af "afade=t=in:st=0:d=1,afade=t=out:st=19:d=1,loudnorm=I=-18:TP=-1.5:LRA=11" \
  -ar 48000 -ac 2 -c:a libmp3lame -b:a 192k fallback_bed.mp3
```

- `-stream_loop -1 -t 20` loops the source and cuts to the gap length.
- `I=-18` (a touch quieter than segments) so it sits *under* the next spoken segment; `afade`
  in/out so any cut point is clean. Zero-latency, zero-cost.

---

## Ties back to the data model

```
schedule_slots.status:  planned → rendering → ready → aired
   render/<slot_id>/
     script.json        (stage 1, OpenRouter)
     vo_000.wav …       (stage 2, ElevenLabs TTS, one per utterance)
     voiceover.wav      (stage 2, concatenated VO track)
     bed.wav  jingle.wav(stage 3, library lookup or EL Music, cached by prompt_hash)
     segment.wav        (stage 4 mix, pre-loudnorm)
     segment_final.mp3  → schedule_slots.audio_path  (stage 4, two-pass R128)
     fallback_bed.mp3   → queue safety asset
```

## Consistency rules baked in (from prior project learnings)
- **One canonical intermediate format** (48 kHz / stereo / s16le) on every input before any
  mix node — prevents level/format surprises in the graph.
- **One loudness target station-wide** (−16 LUFS) across segments, jingles, beds, fallback →
  no audible jumps between talk, music, and gap-fill.
- **Emotion tags preserved verbatim** from script JSON into the `eleven_v3` TTS payload —
  delivery control, not decoration.
- **Diacritic safety:** if a station's language uses å/ä/ö (etc.), pass UTF-8 straight
  through to ElevenLabs; never "fix" language with regex over the JSON.
