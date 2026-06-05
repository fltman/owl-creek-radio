import { useCallback, useEffect, useState } from "react";
import { api, mediaUrl } from "../../api/client";
import type {
  MusicGenerateRequest,
  MusicQuery,
  MusicRole,
  MusicTrack,
} from "../../api/types";

// Browse the hybrid music library (library + elevenlabs), filter by role/mood/
// source, preview tracks, register an existing file (Suno-batch import), and
// kick off an on-demand ElevenLabs Music generation.

const ROLES: MusicRole[] = [
  "bed",
  "jingle",
  "station_id",
  "track",
  "stinger",
  "fallback",
];

const STATUS_STYLE: Record<string, string> = {
  ready: "border-teal-deep/70 bg-teal-deep/20 text-teal-glow",
  generating: "border-amber-deep/70 bg-amber-deep/20 text-amber-glow",
  failed: "border-signal-red/60 bg-signal-red/10 text-signal-red",
};

// "last played" relative label so the least-recently-played rotation is legible
// at a glance ("never", "12m ago", "3d ago"). Tolerates a null/blank timestamp.
function lastPlayedLabel(iso: string | null | undefined): string {
  if (!iso) return "never played";
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "never played";
  const secs = Math.max(0, (Date.now() - then) / 1000);
  if (secs < 60) return "just now";
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

export function MusicLibrary() {
  const [tracks, setTracks] = useState<MusicTrack[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const [roleFilter, setRoleFilter] = useState<MusicRole | "">("");
  const [sourceFilter, setSourceFilter] = useState<"" | "library" | "elevenlabs">(
    "",
  );
  const [search, setSearch] = useState("");

  // generation form
  const [genPrompt, setGenPrompt] = useState("");
  const [genLengthMs, setGenLengthMs] = useState(20000);
  const [genRole, setGenRole] = useState<MusicRole>("bed");
  const [genInstrumental, setGenInstrumental] = useState(true);
  const [generating, setGenerating] = useState(false);

  const load = useCallback(async () => {
    const q: MusicQuery = {
      role: roleFilter || undefined,
      source: sourceFilter || undefined,
      q: search.trim() || undefined,
    };
    try {
      const data = await api.listMusic(q);
      setTracks(data);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load library");
    }
  }, [roleFilter, sourceFilter, search]);

  useEffect(() => {
    void load();
  }, [load]);

  const generate = async () => {
    if (!genPrompt.trim()) return;
    setGenerating(true);
    setNote(null);
    const req: MusicGenerateRequest = {
      prompt: genPrompt.trim(),
      music_length_ms: Math.min(600000, Math.max(3000, genLengthMs)),
      role: genRole,
      force_instrumental: genInstrumental,
    };
    try {
      const res = await api.generateMusic(req);
      setNote(`Generation queued (track #${res.id}, ${res.status}).`);
      setGenPrompt("");
      await load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "generation failed");
    } finally {
      setGenerating(false);
    }
  };

  const remove = async (id: number) => {
    try {
      await api.deleteMusic(id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "delete failed");
    }
  };

  return (
    <div className="space-y-4">
      {/* generation */}
      <div className="panel-pad">
        <h2 className="mb-3 text-lg font-semibold">Generate music (on demand)</h2>
        <div className="grid grid-cols-1 gap-2 md:grid-cols-4">
          <textarea
            className="textarea md:col-span-4"
            placeholder="Prompt — “low cello drone, dripping water on delay, distant sawmill hum, one breath of wind through firs”"
            value={genPrompt}
            onChange={(e) => setGenPrompt(e.target.value)}
          />
          <div>
            <label className="label">Length (ms)</label>
            <input
              className="input"
              type="number"
              min={3000}
              max={600000}
              step={1000}
              value={genLengthMs}
              onChange={(e) => setGenLengthMs(Number(e.target.value))}
            />
          </div>
          <div>
            <label className="label">Role</label>
            <select
              className="select"
              value={genRole}
              onChange={(e) => setGenRole(e.target.value as MusicRole)}
            >
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-end">
            <label className="flex cursor-pointer items-center gap-2 text-sm text-fog-300">
              <input
                type="checkbox"
                checked={genInstrumental}
                onChange={(e) => setGenInstrumental(e.target.checked)}
                className="h-4 w-4 accent-amber-glow"
              />
              Instrumental
            </label>
          </div>
          <div className="flex items-end">
            <button
              type="button"
              className="btn-primary w-full"
              onClick={() => void generate()}
              disabled={generating || !genPrompt.trim()}
            >
              {generating ? "Queuing…" : "Generate"}
            </button>
          </div>
        </div>
        {note && <p className="mt-2 text-xs text-teal-glow">{note}</p>}
      </div>

      {/* library */}
      <div className="panel-pad">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Music Library</h2>
          <div className="flex flex-wrap items-center gap-2">
            <input
              className="input max-w-[180px]"
              placeholder="Search…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <select
              className="select max-w-[140px]"
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value as MusicRole | "")}
            >
              <option value="">all roles</option>
              {ROLES.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
            <select
              className="select max-w-[150px]"
              value={sourceFilter}
              onChange={(e) =>
                setSourceFilter(
                  e.target.value as "" | "library" | "elevenlabs",
                )
              }
            >
              <option value="">all sources</option>
              <option value="library">library</option>
              <option value="elevenlabs">elevenlabs</option>
            </select>
          </div>
        </div>

        {error && <p className="mb-3 text-sm text-signal-red">{error}</p>}

        {tracks.length === 0 ? (
          <p className="text-sm text-fog-400">
            No tracks. Import a Suno-batch file via the backend, or generate one
            above.
          </p>
        ) : (
          <ul className="space-y-2">
            {tracks.map((t) => (
              <li
                key={t.id}
                className="rounded-lg border border-ink-500/60 bg-ink-900/50 px-4 py-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium text-fog-200">
                        {t.title ?? `Track #${t.id}`}
                      </span>
                      <span className="chip">{t.role}</span>
                      <span className="chip">{t.source}</span>
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider ${
                          STATUS_STYLE[t.status] ?? ""
                        }`}
                      >
                        {t.status}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-fog-400">
                      {[t.mood, t.genre, t.tempo, t.bpm ? `${t.bpm}bpm` : null]
                        .filter(Boolean)
                        .join(" · ")}
                      {t.duration_sec ? ` · ${t.duration_sec}s` : ""}
                    </div>
                    {/* rotation — least-recently-played picks the next track, so
                        surface how often / how recently each has aired. */}
                    <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                      <span
                        className="inline-flex items-center gap-1 rounded-full border border-teal-deep/50 bg-teal-deep/10 px-2 py-0.5 text-teal-glow/90"
                        title="Times this track has aired"
                      >
                        <span aria-hidden="true">▶</span>
                        {t.play_count ?? 0} play{(t.play_count ?? 0) === 1 ? "" : "s"}
                      </span>
                      <span
                        className="inline-flex items-center gap-1 rounded-full border border-ink-500 bg-ink-700/50 px-2 py-0.5 text-fog-400"
                        title={
                          t.last_played_at
                            ? `Last aired ${t.last_played_at}`
                            : "Has not aired yet"
                        }
                      >
                        <span aria-hidden="true">⟲</span>
                        {lastPlayedLabel(t.last_played_at)}
                      </span>
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn-danger shrink-0"
                    onClick={() => void remove(t.id)}
                  >
                    Delete
                  </button>
                </div>
                {t.status === "ready" && t.path && (
                  <audio
                    controls
                    preload="none"
                    src={mediaUrl(t.path)}
                    className="mt-2 w-full"
                  />
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
