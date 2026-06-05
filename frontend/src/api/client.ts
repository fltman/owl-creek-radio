// Typed fetch wrapper around the FastAPI backend.
//
// Base URL resolution: VITE_API_BASE (e.g. http://localhost:8090). In dev, Vite
// proxies /api and /media to the backend too, so a blank VITE_API_BASE works as
// same-origin. We normalize a trailing slash away.
import type {
  CallerLookup,
  ClockWheelResponse,
  ComingUpItem,
  DirectorPlanRequest,
  DirectorPlanResult,
  FulfillResult,
  Health,
  HotlineClientToolRequest,
  HotlineClientToolResult,
  MemoryEventCreate,
  MusicGenerateRequest,
  MusicGenerateResult,
  MusicQuery,
  MusicRegister,
  MusicStatusResult,
  HistoryItem,
  MusicTrack,
  NightPhaseInfo,
  NowPlaying,
  ProgressRequest,
  ProgressResult,
  RenderStatus,
  Show,
  ShowCreate,
  ShowUpdate,
  Slot,
  SlotCreate,
  SongRequest,
  SongRequestCreate,
  StationContext,
  StationContextUpdate,
  StationMemory,
  StationMemoryEvent,
  Tip,
  TipCreate,
} from "./types";

const RAW_BASE = (import.meta.env.VITE_API_BASE ?? "").trim();
export const API_BASE = RAW_BASE.replace(/\/+$/, "");

export const AGENT_ID = (
  import.meta.env.VITE_ELEVENLABS_AGENT_ID ?? ""
).trim();

export class ApiError extends Error {
  status: number;
  body: unknown;
  constructor(status: number, message: string, body?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

type Query = Record<
  string,
  string | number | boolean | undefined | null
>;

function buildUrl(path: string, query?: Query): string {
  const qs = query
    ? Object.entries(query)
        .filter(([, v]) => v !== undefined && v !== null && v !== "")
        .map(
          ([k, v]) =>
            `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`,
        )
        .join("&")
    : "";
  return `${API_BASE}${path}${qs ? `?${qs}` : ""}`;
}

interface RequestOptions {
  method?: string;
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(
  path: string,
  opts: RequestOptions = {},
): Promise<T> {
  const { method = "GET", query, body, signal } = opts;
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  const res = await fetch(buildUrl(path, query), {
    method,
    headers,
    body: payload,
    signal,
  });

  // 204 No Content (e.g. /player/now-playing when nothing is airing).
  if (res.status === 204) {
    return undefined as T;
  }

  const text = await res.text();
  const data = text ? safeJson(text) : undefined;

  if (!res.ok) {
    let detail = res.statusText;
    if (data && typeof data === "object" && "detail" in data) {
      detail = String((data as { detail: unknown }).detail);
    }
    throw new ApiError(res.status, detail, data);
  }
  return data as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

/** Resolve a backend-relative media path to a browser-loadable URL. */
export function mediaUrl(path: string | null | undefined): string {
  if (!path) return "";
  if (/^https?:\/\//i.test(path)) return path;
  if (path.startsWith("/media")) return `${API_BASE}${path}`;
  // Backend stores paths relative to MEDIA_DIR; serve via /media.
  const clean = path.replace(/^\/+/, "");
  return `${API_BASE}/media/${clean}`;
}

export const api = {
  // -- Station context ------------------------------------------------------
  getStationContext: () =>
    request<StationContext>("/api/station-context"),
  updateStationContext: (patch: StationContextUpdate) =>
    request<StationContext>("/api/station-context", {
      method: "PUT",
      body: patch,
    }),

  // -- Shows ----------------------------------------------------------------
  listShows: (enabled?: boolean) =>
    request<Show[]>("/api/shows", {
      query: enabled === undefined ? undefined : { enabled },
    }),
  getShow: (id: number) => request<Show>(`/api/shows/${id}`),
  createShow: (show: ShowCreate) =>
    request<Show>("/api/shows", { method: "POST", body: show }),
  updateShow: (id: number, patch: ShowUpdate) =>
    request<Show>(`/api/shows/${id}`, { method: "PUT", body: patch }),
  deleteShow: (id: number, hard = false) =>
    request<void>(`/api/shows/${id}`, {
      method: "DELETE",
      query: hard ? { hard: true } : undefined,
    }),

  // -- Director -------------------------------------------------------------
  directorPlan: (req: DirectorPlanRequest = {}) =>
    request<DirectorPlanResult>("/api/director/plan", {
      method: "POST",
      body: req,
    }),
  // Returns { wheel, tail } — the wheel template plus the ordered tail of
  // upcoming slots (see ClockWheelResponse).
  clockWheel: () =>
    request<ClockWheelResponse>("/api/director/clock-wheel"),

  // -- Slots ----------------------------------------------------------------
  listSlots: (q?: {
    status?: string;
    limit?: number;
    before_seq?: number;
    after_seq?: number;
  }) => request<Slot[]>("/api/slots", { query: q }),
  getSlot: (id: number) => request<Slot>(`/api/slots/${id}`),
  createSlot: (slot: SlotCreate) =>
    request<Slot>("/api/slots", { method: "POST", body: slot }),
  deleteSlot: (id: number) =>
    request<void>(`/api/slots/${id}`, { method: "DELETE" }),
  requeueSlot: (id: number) =>
    request<Slot>(`/api/slots/${id}/requeue`, { method: "POST" }),

  // -- Render ---------------------------------------------------------------
  renderStatus: (signal?: AbortSignal) =>
    request<RenderStatus>("/api/render/status", { signal }),
  renderTick: () =>
    request<unknown>("/api/render/tick", { method: "POST" }),
  renderSlot: (id: number) =>
    request<unknown>(`/api/render/slot/${id}`, { method: "POST" }),
  setRenderWorker: (running: boolean) =>
    request<unknown>("/api/render/worker", {
      method: "POST",
      body: { running },
    }),

  // -- Player ---------------------------------------------------------------
  // 204 → undefined when nothing is airing yet.
  nowPlaying: (signal?: AbortSignal) =>
    request<NowPlaying | undefined>("/api/player/now-playing", { signal }),
  next: (finishedSlotId?: number) =>
    request<NowPlaying>("/api/player/next", {
      query:
        finishedSlotId === undefined
          ? undefined
          : { finished_slot_id: finishedSlotId },
    }),
  progress: (p: ProgressRequest) =>
    request<ProgressResult>("/api/player/progress", {
      method: "POST",
      body: p,
    }),
  comingUp: (limit = 5) =>
    request<ComingUpItem[]>("/api/player/coming-up", { query: { limit } }),
  // The current in-world night phase (arc-of-the-night) for the player atmosphere.
  nightPhase: (signal?: AbortSignal) =>
    request<NightPhaseInfo>("/api/night", { signal }),
  // Recently-aired segments (newest first) for the rewind / "earlier tonight" feed.
  history: (limit = 20) =>
    request<HistoryItem[]>("/api/player/history", { query: { limit } }),
  // Admin: find a caller's tips/shoutouts/dedications + which slot each aired in.
  searchCallers: (name: string) =>
    request<CallerLookup>("/api/callers", { query: { name } }),

  // -- Hotline --------------------------------------------------------------
  hotlineClientTool: (req: HotlineClientToolRequest) =>
    request<HotlineClientToolResult>("/api/hotline/client-tool", {
      method: "POST",
      body: req,
    }),
  createTipManual: (tip: TipCreate) =>
    request<Tip>("/api/hotline/tips", { method: "POST", body: tip }),
  createSongRequestManual: (req: SongRequestCreate) =>
    request<SongRequest>("/api/hotline/song-requests", {
      method: "POST",
      body: req,
    }),

  // -- Tips -----------------------------------------------------------------
  listTips: (status?: string) =>
    request<Tip[]>("/api/tips", { query: status ? { status } : undefined }),
  createTip: (tip: TipCreate) =>
    request<Tip>("/api/tips", { method: "POST", body: tip }),
  deleteTip: (id: number) =>
    request<void>(`/api/tips/${id}`, { method: "DELETE" }),

  // -- Song requests --------------------------------------------------------
  listSongRequests: (status?: string) =>
    request<SongRequest[]>("/api/song-requests", {
      query: status ? { status } : undefined,
    }),
  createSongRequest: (req: SongRequestCreate) =>
    request<SongRequest>("/api/song-requests", {
      method: "POST",
      body: req,
    }),
  deleteSongRequest: (id: number) =>
    request<void>(`/api/song-requests/${id}`, { method: "DELETE" }),
  fulfillSongRequest: (id: number) =>
    request<FulfillResult>(`/api/song-requests/${id}/fulfill`, {
      method: "POST",
    }),

  // -- Music ----------------------------------------------------------------
  listMusic: (q?: MusicQuery) =>
    request<MusicTrack[]>("/api/music", { query: q as Query }),
  registerMusic: (track: MusicRegister) =>
    request<MusicTrack>("/api/music", { method: "POST", body: track }),
  generateMusic: (req: MusicGenerateRequest) =>
    request<MusicGenerateResult>("/api/music/generate", {
      method: "POST",
      body: req,
    }),
  musicStatus: (id: number) =>
    request<MusicStatusResult>(`/api/music/${id}/status`),
  deleteMusic: (id: number) =>
    request<void>(`/api/music/${id}`, { method: "DELETE" }),

  // -- Memory ---------------------------------------------------------------
  getMemory: () => request<StationMemory>("/api/memory"),
  updateMemory: (state: Record<string, unknown>) =>
    request<StationMemory>("/api/memory", { method: "PUT", body: { state } }),
  listMemoryEvents: () =>
    request<StationMemoryEvent[]>("/api/memory/events"),
  appendMemoryEvent: (event: MemoryEventCreate) =>
    request<StationMemoryEvent>("/api/memory/events", {
      method: "POST",
      body: event,
    }),

  // -- Health ---------------------------------------------------------------
  health: () => request<Health>("/api/health"),
};
