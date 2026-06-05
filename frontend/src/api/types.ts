// TypeScript mirrors of the backend DTOs (see docs/02-api-and-data-model.md).
// These follow the SQLite schema + REST contract exactly; JSON array columns
// (voices, data_sources) are typed as string[] as the API serializes them.

export type ShowType =
  | "news"
  | "weather"
  | "commercial"
  | "talk"
  | "music_block"
  | "station_id";

export type DataSource = "hotline_tips" | "song_requests";

export type SlotStatus =
  | "planned"
  | "rendering"
  | "ready"
  | "aired"
  | "failed";

export type MusicSource = "library" | "elevenlabs";

export type MusicRole =
  | "bed"
  | "jingle"
  | "station_id"
  | "track"
  | "stinger"
  | "fallback";

export type MusicStatus = "generating" | "ready" | "failed";

export type TipStatus = "pending" | "used";

// The DB CHECK constraint allows pending|matched|generated|aired. Phase 3 also
// surfaces a transient "generating" state (an ElevenLabs Music job is in flight
// for a request with no library match). Keep both spellings so the UI is
// forward/back-compatible with whatever the backend emits.
export type SongRequestStatus =
  | "pending"
  | "matched"
  | "generating"
  | "generated"
  | "aired";

// Wheel roles the Director resolves a slot to (docs/03 §1). Surfaced inside the
// structured intent so the admin wheel can show the felt rhythm.
export type WheelRole =
  | "STATION_ID"
  | "MUSIC"
  | "TALK"
  | "NEWS"
  | "WEATHER"
  | "COMMERCIAL"
  | "FLEX";

export type MemoryEventKind = "aired" | "caller" | "note" | "request";

// ---------------------------------------------------------------------------
// Station context (singleton)
// ---------------------------------------------------------------------------
export interface StationContext {
  id: number;
  name: string;
  call_sign: string | null;
  slogan: string | null;
  city: string | null;
  setting: string | null;
  mood: string | null;
  era: string | null;
  language: string;
  on_air_rules: string | null;
  constraints: string | null;
  writer_model: string;
  director_model: string;
  updated_at: string;
}

export type StationContextUpdate = Partial<
  Omit<StationContext, "id" | "updated_at">
>;

// ---------------------------------------------------------------------------
// Shows
// ---------------------------------------------------------------------------
export interface Show {
  id: number;
  name: string;
  type: ShowType;
  voices: string[];
  prompt: string;
  data_sources: DataSource[];
  cadence: string | null;
  duration_sec: number;
  music_mood: string | null;
  enabled: boolean;
  created_at?: string;
  updated_at?: string;
}

export type ShowCreate = Omit<
  Show,
  "id" | "created_at" | "updated_at"
>;
export type ShowUpdate = Partial<ShowCreate>;

// ---------------------------------------------------------------------------
// Slot intent (the Director's note on what a slot should do)
// ---------------------------------------------------------------------------
// The backend stores `intent` as a TEXT column and parses it as JSON at the API
// boundary (routers/director.py::_slot_dict, routers/player.py). So a slot's
// `intent` arrives either as:
//   • a structured object (the Director's plan — phase 2/3), or
//   • a plain string (legacy / manual inserts via Player/ShowList "render now"),
//   • null.
// Everything here is optional/back-compatible; surface only what's present.

// A memory callback the Director scheduled into a talk slot (docs/03 §7).
export interface IntentCallback {
  // A caller owed a shoutout, or a remembered name to reference.
  caller?: string | null;
  name?: string | null;
  topic?: string | null;
  shoutout_owed?: boolean;
  // A recurring bit due to land this lap.
  bit?: string | null;
  description?: string | null;
  summary?: string | null;
}

export interface SlotIntent {
  // Wheel bookkeeping (phase 2).
  wheel_role?: WheelRole | string;
  wheel_position?: WheelRole | string;
  show_type?: ShowType | string;
  slot_index?: number;

  // Injection (docs/03 §4): hotline tips folded into a talk slot's script.
  tip_ids?: number[];

  // A song request bound to a music slot: a matched/queued track + the dedication.
  track_id?: number | null;
  music_track_id?: number | null;
  track_title?: string | null;
  song_request_id?: number | null;
  shoutout?: string | null;
  // A track still being generated (no library match) reserved out ahead.
  pending_track_job?: number | null;

  // Memory continuity (docs/03 §7): owed shoutouts, recurring bits, threads.
  callbacks?: IntentCallback[];
  recurring_bit?: IntentCallback | string | null;
  recent_threads?: Array<{ summary?: string; slot_index?: number } | string>;

  // Free-form note the Director may attach.
  note?: string | null;

  // Tolerate any future keys without breaking the type.
  [key: string]: unknown;
}

// What an `intent` field can actually be on the wire.
export type Intent = string | SlotIntent | null;

// ---------------------------------------------------------------------------
// Schedule slots
// ---------------------------------------------------------------------------
export interface Slot {
  id: number;
  seq: number;
  show_id: number | null;
  intent: Intent;
  status: SlotStatus;
  script: string | null;
  audio_path: string | null;
  duration_sec: number | null;
  music_track_id: number | null;
  composition_log: string | null;
  error: string | null;
  render_attempts: number;
  planned_at: string;
  rendered_at: string | null;
  aired_at: string | null;
  // Convenience join the backend may include for display.
  show_name?: string | null;
  show_type?: ShowType | null;
}

export interface SlotCreate {
  show_id: number;
  intent?: string;
  song_request_ids?: number[];
  after_seq?: number;
}

// ---------------------------------------------------------------------------
// Director
// ---------------------------------------------------------------------------
export interface DirectorPlanRequest {
  count?: number;
  reason?: string;
}

export interface DirectorPlanResult {
  appended: number;
  planned_total: number;
  slots: Slot[];
}

// GET /api/director/clock-wheel returns the wheel template plus the ordered tail
// of upcoming slots (planned+rendering+ready). Each tail slot is a Slot with a
// joined show_name/show_type and a (possibly structured) intent.
export interface ClockWheelResponse {
  wheel: string[];
  tail: Slot[];
}

// ---------------------------------------------------------------------------
// Render status
// ---------------------------------------------------------------------------
export interface RenderBuffer {
  ready_count: number;
  ready_seconds: number;
  target_seconds: number;
  planned_count: number;
  rendering_count: number;
}

export interface RenderPlayhead {
  current_slot_id: number | null;
  current_seq: number | null;
  offset_sec: number;
  ready_ahead_seconds: number;
}

export interface RenderStatus {
  worker_running: boolean;
  current_render_slot_id: number | null;
  buffer: RenderBuffer;
  playhead: RenderPlayhead;
  gap_risk: boolean;
  last_error: string | null;
}

// ---------------------------------------------------------------------------
// Player / playhead
// ---------------------------------------------------------------------------
// What kind of fallback bridged the gap (only meaningful when is_fallback):
//   "bed"       — the looping ambient gap bed (loop while polling /next).
//   "evergreen" — a short, finite, pre-rendered Glassfall community bulletin;
//                 play it through ONCE then call /next again (still is_fallback,
//                 so no real slot is marked aired). See PLAN §3.5 rung 1.
// Absent (undefined) on real slots and on legacy/plain-bed payloads → treat as
// "bed".
export type FallbackKind = "evergreen" | "bed";

// now-playing and next both return a "now-playing" shaped payload. The fallback
// bed comes back as id:-1 with is_fallback:true and no real slot consumed.
// Phase 4 — when a music_block/song slot is on air the backend surfaces the
// actual track it is airing so the player can render a real "NOW PLAYING ♪"
// state instead of just the DJ's talk. All fields are optional/back-compatible:
// older payloads (and every non-music slot) simply omit them and the UI falls
// back to the talk/bulletin/bed states. A dedication (`track_dedication`, "for
// <caller>") is present only when the track airs a listener's song request.
export interface NowPlayingMusic {
  /** The library/EL track id being aired in this slot. */
  music_track_id?: number | null;
  /** The track's display title (the song the DJ is spinning). */
  track_title?: string | null;
  /** Performer/credit when the library row carries one. */
  track_artist?: string | null;
  /** Mood facet for a tasteful sub-label under the title. */
  track_mood?: string | null;
  track_genre?: string | null;
  /** "for <caller>" — set only when this track answers a song request. */
  track_dedication?: string | null;
  /** True for a sung station ident airing as the music asset. */
  is_station_id?: boolean;
}

export interface NowPlaying extends NowPlayingMusic {
  slot_id: number;
  seq: number | null;
  show_id: number | null;
  show_name: string | null;
  show_type: ShowType | null;
  intent: Intent;
  script: string | null;
  audio_path: string | null;
  duration_sec: number | null;
  offset_sec: number;
  is_fallback: boolean;
  /** Which gap-ladder rung this is (only when is_fallback). Absent → "bed". */
  fallback_kind?: FallbackKind;
}

export interface ProgressRequest {
  slot_id: number;
  offset_sec: number;
  playing: boolean;
}

// The in-world night phase for the player's atmosphere strip (GET /api/night).
export interface NightPhaseInfo {
  key: string;
  label: string;
  time_phrase: string;
}

// Caller lookup (Admin) — a tip/shoutout/dedication a caller left + which slot
// it aired in (GET /api/callers?name=...).
export interface CallerItem {
  kind: "shoutout" | "tip" | "song_request";
  caller_name: string | null;
  text: string | null;
  topic: string | null;
  status: string;
  slot_id: number | null;
  slot_seq: number | null;
  slot_status: string | null;
  show_name: string | null;
  aired_at: string | null;
  created_at: string | null;
}

export interface CallerLookup {
  caller: string;
  count: number;
  aired_count: number;
  items: CallerItem[];
}

// A recently-aired segment for the "earlier tonight" / rewind feed
// (GET /api/player/history). Carries the cached audio + enough show/track/script
// to replay and render the segment's card, plus a host-voiced recap one-liner.
export interface HistoryItem {
  slot_id: number;
  seq: number;
  show_id: number | null;
  show_name: string | null;
  show_type: ShowType | null;
  intent: Intent;
  script: unknown;
  audio_path: string | null;
  audio_url: string | null;
  duration_sec: number | null;
  music_track_id: number | null;
  track_title: string | null;
  track_mood: string | null;
  track_genre: string | null;
  aired_at: string | null;
  recap: string | null;
}

export interface ProgressResult {
  ready_ahead_seconds: number;
  should_prefetch: boolean;
}

export interface ComingUpItem {
  slot_id: number;
  seq: number;
  show_id: number | null;
  show_name: string | null;
  show_type: ShowType | null;
  intent: Intent;
  status: SlotStatus;
  duration_sec: number | null;
  // Phase 4 — for an upcoming music_block/song slot the backend may surface the
  // track that's queued so the rail can show a small ♪ + title. Optional /
  // back-compatible; the intent's `track_title` remains the fallback source.
  music_track_id?: number | null;
  track_title?: string | null;
}

// ---------------------------------------------------------------------------
// Hotline
// ---------------------------------------------------------------------------
export type HotlineAction =
  | "add_song_request"
  | "add_tip"
  | "add_shoutout";

export interface HotlineClientToolRequest {
  action: HotlineAction;
  conversation_id: string;
  payload: Record<string, unknown>;
}

export interface HotlineClientToolResult {
  ok: boolean;
  tip_id?: number;
  song_request_id?: number;
  shoutout_id?: number;
  spoken_confirmation?: string;
}

// ---------------------------------------------------------------------------
// Tips
// ---------------------------------------------------------------------------
export interface Tip {
  id: number;
  topic: string | null;
  text: string;
  caller_name: string | null;
  conversation_id: string | null;
  status: TipStatus;
  // The slot this tip was injected into (docs/03 §4). The backend may also
  // surface the slot's seq for a friendlier "→ slot #<seq>" label.
  used_in_slot_id: number | null;
  used_in_slot_seq?: number | null;
  created_at: string;
}

export interface TipCreate {
  topic?: string;
  text: string;
  caller_name?: string;
}

// ---------------------------------------------------------------------------
// Song requests
// ---------------------------------------------------------------------------
export interface SongRequest {
  id: number;
  description: string;
  title: string | null;
  artist: string | null;
  dedication: string | null;
  caller_name: string | null;
  is_explicit: boolean;
  conversation_id: string | null;
  status: SongRequestStatus;
  // The library/EL track this request resolved to, plus (when the backend joins
  // it) the track's title for a readable "matched: <title>" label.
  music_track_id: number | null;
  music_track_title?: string | null;
  // The slot this request was injected into (docs/03 §4), and optionally its seq.
  used_in_slot_id: number | null;
  used_in_slot_seq?: number | null;
  created_at: string;
}

export interface SongRequestCreate {
  description: string;
  title?: string;
  artist?: string;
  dedication?: string;
  caller_name?: string;
  is_explicit?: boolean;
}

export interface FulfillResult {
  resolution: "matched" | "generating";
  music_track_id?: number;
}

// ---------------------------------------------------------------------------
// Music
// ---------------------------------------------------------------------------
export interface MusicTrack {
  id: number;
  source: MusicSource;
  role: MusicRole;
  title: string | null;
  mood: string | null;
  genre: string | null;
  tempo: string | null;
  bpm: number | null;
  is_instrumental: boolean;
  duration_sec: number | null;
  path: string | null;
  prompt: string | null;
  prompt_hash: string | null;
  composition_log: string | null;
  status: MusicStatus;
  output_format: string | null;
  created_at: string;
  // Phase 4 rotation — the renderer plays library tracks least-recently-played,
  // so the admin library surfaces how often / how recently each has aired.
  // Optional + back-compatible: older payloads omit these (treat as 0 / never).
  play_count?: number | null;
  last_played_at?: string | null;
}

export interface MusicRegister {
  source?: MusicSource;
  role: MusicRole;
  title?: string;
  mood?: string;
  genre?: string;
  tempo?: string;
  bpm?: number;
  is_instrumental?: boolean;
  duration_sec?: number;
  path: string;
  prompt?: string;
}

export interface MusicGenerateRequest {
  prompt: string;
  music_length_ms: number;
  output_format?: string;
  force_instrumental?: boolean;
  role: MusicRole;
  song_request_id?: number;
}

export interface MusicGenerateResult {
  id: number;
  status: MusicStatus;
}

export interface MusicStatusResult {
  id: number;
  status: MusicStatus;
  path: string | null;
}

export interface MusicQuery {
  source?: MusicSource;
  mood?: string;
  genre?: string;
  tempo?: string;
  role?: MusicRole;
  q?: string;
}

// ---------------------------------------------------------------------------
// Memory
// ---------------------------------------------------------------------------
// The `state` blob is free-form JSON the backend shallow-merges (services/
// memory.py), so the structured shapes below are all best-effort: every field
// is optional and the readable view degrades to whatever is present. The shapes
// mirror docs/03 §7 (the station_memory doc) and the post-air hook's writes —
// callers carry { last_heard_slot, shoutout_owed } and may also gain a topic /
// running joke / mention_count over a night; running bits are a slot-count
// cadence ({ last_used_slot, recurrence_target }); recent_threads is the rolling
// "earlier tonight" window. Anything unrecognised is tolerated and shown raw in
// the advanced JSON affordance.

// One remembered caller (docs/03 §7: callers[name] → {...}). The map key is the
// caller's name; this is the value shape. Phase-6 may grow `mention_count`,
// `topic` and `running_joke` as the host keeps talking to the same people.
export interface MemoryCaller {
  /** Slot index where the host last had this caller on air (clockless). */
  last_heard_slot?: number | null;
  /** The Director owes this caller a shoutout — pulled into a future talk slot. */
  shoutout_owed?: boolean;
  /** What this caller called about (e.g. "the brown shoe by the lake"). */
  topic?: string | null;
  /** A running joke the host shares with this caller. */
  running_joke?: string | null;
  /** How many times this caller has surfaced across the night. */
  mention_count?: number | null;
  /** Tolerate any future per-caller keys. */
  [key: string]: unknown;
}

// A recurring Glassfall bit (the brown shoe, the 2:53 clocks, the sawmill
// lullaby, the owls on the courthouse roof, the damn-fine coffee/pie). It recurs
// as a slot-count cadence: due when `slot_index - last_used_slot >= recurrence_target`.
export interface MemoryRunningBit {
  id?: string | number | null;
  description?: string | null;
  last_used_slot?: number | null;
  recurrence_target?: number | null;
  [key: string]: unknown;
}

// A rolling "earlier tonight" thread the host can reference back to.
export interface MemoryThread {
  summary?: string | null;
  slot_id?: number | null;
  slot_index?: number | null;
  seq?: number | null;
  [key: string]: unknown;
}

// Best-effort typed view over the free-form `state` blob. All optional.
export interface StationMemoryState {
  callers?: Record<string, MemoryCaller | boolean | null>;
  running_bits?: MemoryRunningBit[];
  recent_threads?: MemoryThread[];
  pending?: {
    tips?: unknown[];
    requests?: unknown[];
    [key: string]: unknown;
  };
  [key: string]: unknown;
}

export interface StationMemory {
  id: number;
  state: StationMemoryState;
  updated_at: string;
  events?: StationMemoryEvent[];
}

export interface StationMemoryEvent {
  id: number;
  kind: MemoryEventKind;
  slot_id: number | null;
  summary: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export interface MemoryEventCreate {
  kind: MemoryEventKind;
  slot_id?: number;
  summary?: string;
  data?: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Health
// ---------------------------------------------------------------------------
export interface Health {
  ok: boolean;
  db: boolean;
  renderer: boolean;
  ffmpeg: boolean;
}
