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

export type SongRequestStatus = "pending" | "matched" | "generated" | "aired";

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
// Schedule slots
// ---------------------------------------------------------------------------
export interface Slot {
  id: number;
  seq: number;
  show_id: number | null;
  intent: string | null;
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
export interface NowPlaying {
  slot_id: number;
  seq: number | null;
  show_id: number | null;
  show_name: string | null;
  show_type: ShowType | null;
  intent: string | null;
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
  intent: string | null;
  status: SlotStatus;
  duration_sec: number | null;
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
  used_in_slot_id: number | null;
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
  music_track_id: number | null;
  used_in_slot_id: number | null;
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
export interface StationMemory {
  id: number;
  state: Record<string, unknown>;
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
