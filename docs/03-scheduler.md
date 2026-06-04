# Free-Running Program Director — Design & Pseudocode

The Director is a perpetual loop that never asks "what time is it?" Instead it asks
**"how many slots have I emitted, and what does the rhythm say should come next?"**
Time is replaced by a monotonically increasing `slot_index` (= `schedule_slots.seq`).
Cadence is expressed as *ratios* and *every-N-slots* rules, so the station has a felt
rhythm without any clock.

---

## 1. The clock wheel without a clock

Keep the *concept* of a radio clock wheel — a repeating template of positions with
rules — but index it by **slot count modulo wheel length**, not by minutes.

```
WHEEL = ordered list of POSITIONS. The Director walks it forever:
        position = WHEEL[ slot_index mod len(WHEEL) ]

POSITION {
  role:        MUSIC | TALK | NEWS | WEATHER | STATION_ID | COMMERCIAL | FLEX
  weight:      relative priority when several shows compete for this role
  allow_inject: bool   # may a hotline tip / song request be pulled in here?
}
```

A concrete wheel for Owl Creek Radio — a **rhythm of 12 slots that loops**, roughly a
3:1 music-to-talk feel with regular furniture:

```
WHEEL (length 12):
  0  STATION_ID    # short ident — top of the wheel
  1  MUSIC
  2  MUSIC
  3  TALK          # host segment (reads tips / banter)
  4  MUSIC
  5  NEWS          # only when news cadence is due (else FLEX→MUSIC)
  6  MUSIC
  7  COMMERCIAL    # stopset
  8  MUSIC
  9  TALK
  10 MUSIC
  11 WEATHER       # only when weather cadence is due (else FLEX→MUSIC)
```

The wheel gives the **shape**; per-show `cadence` rules decide whether a furniture
position actually fires this lap or degrades to music. That two-layer split (wheel
shape + cadence gate) is what makes it feel scheduled while staying free-running.

```
function next_position(slot_index):
    pos = WHEEL[slot_index mod len(WHEEL)]
    lap = slot_index div len(WHEEL)
    return pos, lap
```

---

## 2. Cadence as "every N slots" / ratios — not clock times

```
CADENCE kinds:
  EVERY_N_SLOTS(n)      # station ID every 12 slots (once per lap)
  EVERY_N_OF_ROLE(n,r)  # commercial every 4th MUSIC slot
  RATIO(target)         # keep TALK ≈ 25% of all aired slots
```

Counters (persisted, so they survive restarts):

```
COUNTERS {
  slot_index            # total slots ever emitted
  since_last[show_id]   # slots since this show last aired
  role_count[role]      # how many of each role aired (for ratios)
  music_streak          # consecutive music slots (talk-spacing guard)
}
```

```
function is_due(show, ctx):
    c = show.cadence
    if c.kind == EVERY_N_SLOTS:    return ctx.since_last[show.id] >= c.n
    if c.kind == EVERY_N_OF_ROLE:  return ctx.role_count[c.role] - show.last_role_count >= c.n
    if c.kind == RATIO:
        current = ctx.role_count[show.role] / max(1, ctx.slot_index)
        return current < c.target       # under quota → eligible
```

### Talk/music balance via ratio + anti-clumping guards

```
SPACING_RULES:
  MAX_CONSECUTIVE_TALK      = 1   # never two talk slots back-to-back
  MIN_MUSIC_BETWEEN_TALK    = 2   # ≥2 songs between any two talk breaks
  MIN_SLOTS_BETWEEN_ADS     = 6   # protect from stopset fatigue
  NEWS_WEATHER_NOT_ADJACENT = true

function spacing_ok(role, ctx):
    if role == TALK and ctx.music_streak < MIN_MUSIC_BETWEEN_TALK:           return false
    if role == COMMERCIAL and ctx.since_last_ad < MIN_SLOTS_BETWEEN_ADS:     return false
    if role in {NEWS, WEATHER} and ctx.last_role in {NEWS, WEATHER, COMMERCIAL}: return false
    return true
```

The ratio quota self-corrects: a flurry of tips that injects extra talk pushes the
TALK ratio up, which suppresses further talk until music catches up.

---

## 3. Core selection loop — `plan_next_slot`

Resolves one wheel position into one `schedule_slot` (status `planned`).

```
function plan_next_slot(ctx):
    pos, lap = next_position(ctx.slot_index)
    show   = resolve_show(pos, ctx)
    intent = build_intent(show, pos, ctx)        # tips/track/memory refs to render
    slot   = create_schedule_slot(show_id=show.id, slot_index=ctx.slot_index,
                                  role=show.role, intent=intent, status=PLANNED)
    advance_counters(ctx, show)
    return slot

function resolve_show(pos, ctx):
    candidates = active_shows_for_role(pos.role)
    eligible   = [s for s in candidates if is_due(s, ctx) and spacing_ok(s.role, ctx)]
    if eligible: return weighted_pick(eligible, by="weight")
    return degrade(pos.role, ctx)                # graceful fallback toward MUSIC

function degrade(role, ctx):
    # NEWS → TALK → MUSIC, etc. Music is always available (library guarantees a track).
    for fallback_role in DEGRADE_CHAIN[role]:
        s = first_eligible(fallback_role, ctx)
        if s: return s
    return pick_music_show(ctx)                   # terminal fallback — never fails

function advance_counters(ctx, show):
    ctx.slot_index += 1
    ctx.since_last[show.id] = 0
    for other in active_shows: ctx.since_last[other.id] += 1
    ctx.role_count[show.role] += 1
    ctx.music_streak = (show.role == MUSIC) ? ctx.music_streak + 1 : 0
    ctx.last_role = show.role
    persist(ctx)
```

**Why degradation matters:** in a single-listener free-running station there is no
"dead air at 3am" — only "the next slot must exist." Every role collapses to MUSIC,
and MUSIC collapses to the pre-built library (zero latency, zero cost), so
`resolve_show` can never return nothing.

---

## 4. Injecting fresh hotline tips & song requests

Already-rendered slots are immutable. Fresh input goes into the nearest *future,
not-yet-rendered* slot of the right kind.

```
INJECTION TARGETS:
  song_request → next PLANNED slot, role==MUSIC, allow_inject
  tip/shoutout → next PLANNED slot, role==TALK,  allow_inject
```

### Song requests — library first, generate only if needed

```
function inject_song_request(req):
    track = match_library(req.description)        # mood/genre/tempo tagging
    if track:
        target = first_planned_slot(role=MUSIC, status==PLANNED, allow_inject)
        if target and not target.locked:
            target.intent.track_id = track.id
            target.intent.shoutout = req.requester
            req.status = MATCHED; req.aired_in = target.id
            return
    # No library match → generate async (30–60s+), DON'T block a near slot:
    gen_job = enqueue_elevenlabs_music(req)
    req.status = GENERATING
    target = nth_planned_slot(role=MUSIC, offset=GEN_LEAD_SLOTS)   # reserve ~3 slots out
    target.intent.pending_track_job = gen_job.id
    target.intent.shoutout = req.requester
```

### Tips — feed the script of an upcoming talk slot

```
function inject_tip(tip):
    target = first_planned_slot(role=TALK, status==PLANNED, allow_inject)
    if target and not target.locked:
        target.intent.tip_ids.append(tip.id)
        if count(target.intent.tip_ids) > TIP_SOFT_CAP:
            request_extra_talk_slot(near=target)   # phones light up → station "wakes up"
```

**Locking rule:** a slot becomes `locked` the moment the Renderer starts on it
(status leaves `PLANNED`). Injection only touches `PLANNED && !locked` slots, so a tip
never races a script being written — a late tip simply lands in the next eligible slot.

---

## 5. Keeping the render queue buffered ahead of the playhead

```
HORIZON CONFIG:
  PLAN_AHEAD_SLOTS   = 8     # Director keeps this many PLANNED slots queued
  RENDER_AHEAD_SLOTS = 4     # Renderer keeps this many READY slots ahead of playhead
  RENDER_AHEAD_SECS  = 600   # …and ≥ ~10 min of ready audio
```

The Director plans deeper than the Renderer renders, so injection always has fresh
`PLANNED && !locked` slots to mutate. Planning is **event-driven by playback**, not a
timer:

```
on PLAYER_PROGRESS(current_slot, position_secs):
    reconcile()

function reconcile():
    # A. keep the plan deep enough
    while count(slots where status==PLANNED) < PLAN_AHEAD_SLOTS:
        plan_next_slot(ctx)
    # B. keep the render buffer deep enough (count AND seconds)
    ready_secs = sum(duration of READY slots ahead of playhead)
    while ready_ahead_count() < RENDER_AHEAD_SLOTS or ready_secs < RENDER_AHEAD_SECS:
        next = oldest_planned_slot()
        if not next: break
        kick_renderer(next)            # PLANNED → RENDERING (locks slot)
        ready_secs += estimate_duration(next)

on RENDER_COMPLETE(slot): slot.status = READY; reconcile()
on RENDER_FAILED(slot):
    slot.status = PLANNED; slot.render_attempts += 1
    if slot.render_attempts > MAX_RETRIES: replace_with_fallback(slot)
```

`kick_renderer` is the only thing that locks a slot. Planning runs ahead of rendering,
rendering runs ahead of the playhead, and the playhead chases a buffer continuously
refilled by playback-progress events — no wall clock anywhere.

---

## 6. Gap protection — when the next slot isn't ready in time

```
function get_next_to_play(ctx):
    nxt = oldest_slot_after_playhead(status==READY)
    if nxt: return nxt                  # happy path
    log_underrun(ctx.slot_index)        # telemetry → tune RENDER_AHEAD depth
    # ladder of pre-rendered, zero-latency fallbacks:
    1. return library_bed(matching = current_mood)
    2. return evergreen_station_id()
    3. return ambient_loop()
```

- The fallback is a **bridge, not a replacement** — the still-rendering real slot keeps
  rendering and the next `reconcile()` picks it up once `READY`.
- Fallbacks are pre-rendered library assets (zero latency/cost).
- **Mood match matters:** an eerie station can't paper a gap with cheery filler — the
  bed matches the current segment's mood tags so the seam is felt as atmosphere.
- Repeated underruns ⇒ increase `RENDER_AHEAD_*` or pre-warm slow generators.

---

## 7. `station_memory` — continuity across segments

```
station_memory {
  callers:        { name → { last_heard_slot, topic, running_joke?, shoutout_owed? } }
  running_bits:   [ { id, description, last_used_slot, recurrence_target } ]
  recent_threads: [ { summary, slot_index } ]     # rolling window
  pending:        { tips: [...], requests: [...] } # promised-on-air, not yet aired
  event_log:      append-only [ { slot_index, role, summary, callers_mentioned } ]
}
```

### Read path — the Director schedules callbacks

```
function build_intent(show, pos, ctx):
    mem = read_station_memory()
    intent = base_intent(show, pos, ctx)
    if show.role == TALK:
        intent.tip_ids = unused_tips_for(show)
        for bit in mem.running_bits:                     # recurring bit due?
            if ctx.slot_index - bit.last_used_slot >= bit.recurrence_target:
                intent.recurring_bit = bit; break
        intent.callbacks = [c for c in mem.callers if c.shoutout_owed]   # owed shoutouts
        intent.recent_threads = mem.recent_threads[-K:]  # let host reference earlier moments
    return intent
```

Running bits are themselves a **cadence** (`recurrence_target` in slots); remembered
callers become scheduled callbacks — same clockless slot-count vocabulary as everything
else.

### Write path — memory updates *after a segment airs*

(Not when planned — so fallback-bridged or re-planned content never pollutes memory.)

```
on SEGMENT_AIRED(slot):
    mem = read_station_memory(); s = slot.render_summary
    append_event_log(mem, slot.slot_index, slot.role, s.summary, s.callers)
    for caller in s.callers:
        mem.callers[caller].last_heard_slot = slot.slot_index
        mem.callers[caller].shoutout_owed = false        # debt paid on air
    if slot.intent.recurring_bit:
        mem.running_bits[slot.intent.recurring_bit.id].last_used_slot = slot.slot_index
    for t in slot.intent.tip_ids:  mark_tip_aired(t, slot.id)
    for r in slot.intent.requests: mark_request_aired(r, slot.id)
    mem.recent_threads.append({summary: s.summary, slot_index: slot.slot_index})
    trim(mem.recent_threads, MAX_THREAD_WINDOW)
    write_station_memory(mem)
```

**Guarantees:** a promised shoutout can't silently evaporate (the Director actively
pulls the debt into a future talk slot); running bits land at a felt rhythm; "earlier
tonight" is purely a function of slot distance — fully consistent with the clockless
model.

---

## 8. One tick, end to end

```
loop forever (driven by playback events, never a timer):
    reconcile()                       # plan ahead + render ahead
    when an item ends:  play(get_next_to_play(ctx))     # gap-protected
    when a slot finishes playing:  update station_memory # continuity bookkeeping
    when a tip / request arrives:  inject into nearest PLANNED && !locked slot of right role
```

Everything keys off `slot_index` and slot-relative counters. The only real-world signal
feeding the loop is the listener's own playback progress — which is exactly what makes a
single-listener station feel perpetually, responsively *live*.
