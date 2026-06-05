import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import type {
  MemoryCaller,
  MemoryEventKind,
  MemoryRunningBit,
  MemoryThread,
  StationMemoryEvent,
  StationMemoryState,
} from "../../api/types";

// The station's "night ledger" — what the host remembers as the night runs on.
// The renderer reads a digest of this on every script gen and the post-air hook
// writes it (docs/03 §7). Phase 6 makes the live continuity legible: known
// callers and the shoutouts we owe them, the recurring Glassfall bits and when
// each is next due, the rolling "earlier tonight" threads, and the append-only
// event log. Continuity is keyed by slot distance — never a wall clock — so the
// current slot index (the playhead's seq) lets us render "5 slots ago" and
// "due now" without ever asking what time it is.
//
// The readable view leads; the raw-JSON editor remains as an "advanced"
// affordance for tuning the doc by hand.

const EVENT_KINDS: MemoryEventKind[] = ["aired", "caller", "note", "request"];

// ---------------------------------------------------------------------------
// slot-distance helpers (clockless — everything is relative to `nowSlot`)
// ---------------------------------------------------------------------------

/** "5 slots ago" / "this slot" / "—" — never a clock time. */
function slotsAgo(then: number | null | undefined, now: number | null): string {
  if (then == null) return "never on air";
  if (now == null) return `slot #${then}`;
  const d = now - then;
  if (d <= 0) return "this slot";
  if (d === 1) return "1 slot ago";
  return `${d} slots ago`;
}

interface BitCadence {
  /** Slots since the bit last aired (null if never). */
  since: number | null;
  /** Slots until due (≤0 means due now); null if never used or no target. */
  until: number | null;
  due: boolean;
}

function bitCadence(bit: MemoryRunningBit, now: number | null): BitCadence {
  const target = bit.recurrence_target ?? null;
  const last = bit.last_used_slot ?? null;
  if (now == null || target == null) {
    return { since: last == null || now == null ? null : now - last, until: null, due: last == null };
  }
  const since = last == null ? null : now - last;
  // Never used → due. Otherwise due when slot_index - last >= target.
  const until = last == null ? 0 : target - (now - last);
  return { since, until, due: last == null || until <= 0 };
}

function isCaller(v: MemoryCaller | boolean | null): v is MemoryCaller {
  return typeof v === "object" && v != null;
}

// A single caller normalized for display (the map value can be a bare bool/null).
interface CallerRow {
  name: string;
  topic: string | null;
  runningJoke: string | null;
  mentionCount: number | null;
  lastHeardSlot: number | null;
  owed: boolean;
}

function normalizeCallers(
  callers: StationMemoryState["callers"] | undefined,
): CallerRow[] {
  if (!callers || typeof callers !== "object") return [];
  const rows: CallerRow[] = Object.entries(callers).map(([name, raw]) => {
    if (isCaller(raw)) {
      return {
        name,
        topic: raw.topic ?? null,
        runningJoke: raw.running_joke ?? null,
        mentionCount:
          typeof raw.mention_count === "number" ? raw.mention_count : null,
        lastHeardSlot:
          typeof raw.last_heard_slot === "number" ? raw.last_heard_slot : null,
        owed: raw.shoutout_owed === true,
      };
    }
    // bare `true` is tolerated by the Director as an owed-shoutout marker.
    return {
      name,
      topic: null,
      runningJoke: null,
      mentionCount: null,
      lastHeardSlot: null,
      owed: raw === true,
    };
  });
  // Owed shoutouts float to the top; then most-recently-heard first.
  return rows.sort((a, b) => {
    if (a.owed !== b.owed) return a.owed ? -1 : 1;
    return (b.lastHeardSlot ?? -Infinity) - (a.lastHeardSlot ?? -Infinity);
  });
}

// ---------------------------------------------------------------------------

export function MemoryEditor() {
  const [state, setState] = useState<StationMemoryState>({});
  const [json, setJson] = useState("{}");
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [nowSlot, setNowSlot] = useState<number | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [events, setEvents] = useState<StationMemoryEvent[]>([]);
  const [evtKind, setEvtKind] = useState<MemoryEventKind>("note");
  const [evtSummary, setEvtSummary] = useState("");

  const loadMemory = useCallback(async () => {
    try {
      const mem = await api.getMemory();
      const s = (mem.state ?? {}) as StationMemoryState;
      setState(s);
      setJson(JSON.stringify(s, null, 2));
      setUpdatedAt(mem.updated_at);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load memory");
    }
  }, []);

  const loadEvents = useCallback(async () => {
    try {
      const evs = await api.listMemoryEvents();
      setEvents(evs);
    } catch {
      /* events are optional; ignore */
    }
  }, []);

  // The playhead's current seq is the clockless "now" we measure distances from.
  const loadNow = useCallback(async () => {
    try {
      const rs = await api.renderStatus();
      setNowSlot(rs.playhead.current_seq);
    } catch {
      /* render status optional; distances simply fall back to "slot #N" */
    }
  }, []);

  useEffect(() => {
    void loadMemory();
    void loadEvents();
    void loadNow();
  }, [loadMemory, loadEvents, loadNow]);

  const refreshAll = useCallback(() => {
    void loadMemory();
    void loadEvents();
    void loadNow();
  }, [loadMemory, loadEvents, loadNow]);

  const save = async () => {
    setParseError(null);
    setError(null);
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(json) as Record<string, unknown>;
    } catch (e) {
      setParseError(e instanceof Error ? e.message : "invalid JSON");
      return;
    }
    try {
      const mem = await api.updateMemory(parsed);
      const s = (mem.state ?? parsed) as StationMemoryState;
      setState(s);
      setUpdatedAt(mem.updated_at);
      setJson(JSON.stringify(s, null, 2));
      setSaved(true);
      window.setTimeout(() => setSaved(false), 1500);
    } catch (e) {
      setError(e instanceof Error ? e.message : "save failed");
    }
  };

  const appendEvent = async () => {
    if (!evtSummary.trim()) return;
    try {
      await api.appendMemoryEvent({
        kind: evtKind,
        summary: evtSummary.trim(),
      });
      setEvtSummary("");
      await loadEvents();
    } catch (e) {
      setError(e instanceof Error ? e.message : "append failed");
    }
  };

  const callers = useMemo(
    () => normalizeCallers(state.callers),
    [state.callers],
  );
  const bits = useMemo<MemoryRunningBit[]>(
    () => (Array.isArray(state.running_bits) ? state.running_bits : []),
    [state.running_bits],
  );
  const threads = useMemo<MemoryThread[]>(
    () => (Array.isArray(state.recent_threads) ? state.recent_threads : []),
    [state.recent_threads],
  );
  const owedCount = callers.filter((c) => c.owed).length;
  const dueCount = bits.filter((b) => bitCadence(b, nowSlot).due).length;

  return (
    <div className="space-y-4">
      {/* ---- ledger header ------------------------------------------------ */}
      <div className="panel-pad">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold">The Night Ledger</h2>
            <p className="text-xs text-fog-400">
              What the station remembers tonight — callers, running bits, and the
              threads of the night. Continuity is kept by slot distance, never a
              clock.
            </p>
          </div>
          <div className="flex items-center gap-2 text-right">
            <span className="chip border-teal-deep/50 text-teal-glow">
              now · slot {nowSlot == null ? "—" : `#${nowSlot}`}
            </span>
            <button type="button" className="btn-ghost" onClick={refreshAll}>
              Refresh
            </button>
          </div>
        </div>
        {updatedAt && (
          <p className="text-[11px] text-fog-400">ledger updated {updatedAt}</p>
        )}
        {error && <p className="mt-1 text-xs text-signal-red">{error}</p>}
      </div>

      {/* ---- known callers ------------------------------------------------ */}
      <div className="panel-pad">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold uppercase tracking-widest text-fog-300">
            Known callers
          </h3>
          <span className="text-[11px] text-fog-400">
            {callers.length} remembered
            {owedCount > 0 && (
              <span className="ml-2 text-amber-glow">· {owedCount} owed</span>
            )}
          </span>
        </div>
        {callers.length === 0 ? (
          <p className="text-sm text-fog-400">
            No one has called yet. The line is open, the lamp is on.
          </p>
        ) : (
          <ul className="space-y-2">
            {callers.map((c) => (
              <li
                key={c.name}
                className={`rounded-lg border bg-ink-900/50 px-4 py-3 ${
                  c.owed
                    ? "border-amber-deep/60 shadow-[0_0_18px_-10px_rgba(230,162,74,0.6)]"
                    : "border-ink-500/60"
                }`}
              >
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium text-fog-200">
                    {c.name}
                  </span>
                  {c.owed && (
                    <span className="chip tag-on" title="The Director will pull this debt into a future talk slot">
                      ★ shoutout owed
                    </span>
                  )}
                  {typeof c.mentionCount === "number" && c.mentionCount > 0 && (
                    <span className="chip">
                      ×{c.mentionCount} on air
                    </span>
                  )}
                  <span className="chip border-teal-deep/40 text-teal-glow/90">
                    last heard {slotsAgo(c.lastHeardSlot, nowSlot)}
                  </span>
                </div>
                {(c.topic || c.runningJoke) && (
                  <div className="space-y-0.5 text-sm text-fog-300">
                    {c.topic && (
                      <p>
                        <span className="text-fog-400">about </span>
                        {c.topic}
                      </p>
                    )}
                    {c.runningJoke && (
                      <p className="italic text-fog-400">“{c.runningJoke}”</p>
                    )}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* ---- running bits ------------------------------------------------- */}
      <div className="panel-pad">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold uppercase tracking-widest text-fog-300">
            Running bits
          </h3>
          <span className="text-[11px] text-fog-400">
            {bits.length} recurring
            {dueCount > 0 && (
              <span className="ml-2 text-amber-glow">· {dueCount} due</span>
            )}
          </span>
        </div>
        {bits.length === 0 ? (
          <p className="text-sm text-fog-400">
            No recurring textures set — the brown shoe, the 2:53 clocks, the
            sawmill lullaby all wait to be remembered.
          </p>
        ) : (
          <ul className="space-y-2">
            {bits.map((b, i) => {
              const cad = bitCadence(b, nowSlot);
              return (
                <li
                  key={b.id ?? i}
                  className={`flex items-start justify-between gap-3 rounded-lg border bg-ink-900/50 px-4 py-3 ${
                    cad.due
                      ? "border-amber-deep/60 shadow-[0_0_18px_-10px_rgba(230,162,74,0.6)]"
                      : "border-ink-500/60"
                  }`}
                >
                  <div className="min-w-0">
                    <p className="text-sm text-fog-200">
                      {b.description ?? (b.id != null ? `bit ${b.id}` : "—")}
                    </p>
                    <p className="mt-1 text-[11px] text-fog-400">
                      {b.recurrence_target != null
                        ? `recurs every ${b.recurrence_target} slots`
                        : "no cadence set"}
                      {" · "}
                      {cad.since == null
                        ? "never used"
                        : `last used ${slotsAgo(b.last_used_slot, nowSlot)}`}
                    </p>
                  </div>
                  <span
                    className={`chip shrink-0 ${
                      cad.due ? "tag-on" : "border-teal-deep/40 text-teal-glow/90"
                    }`}
                  >
                    {cad.due
                      ? "due now"
                      : cad.until == null
                        ? "scheduled"
                        : `due in ${cad.until}`}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {/* ---- recent threads ("earlier tonight") --------------------------- */}
      <div className="panel-pad">
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-sm font-semibold uppercase tracking-widest text-fog-300">
            Earlier tonight
          </h3>
          <span className="text-[11px] text-fog-400">
            {threads.length} thread{threads.length === 1 ? "" : "s"}
          </span>
        </div>
        {threads.length === 0 ? (
          <p className="text-sm text-fog-400">
            Nothing has aired yet — the night hasn't started talking back.
          </p>
        ) : (
          <ol className="relative space-y-3 border-l border-ink-500/60 pl-4">
            {threads
              .slice()
              .reverse()
              .map((t, i) => {
                const seq = t.seq ?? t.slot_index ?? null;
                return (
                  <li key={`${t.slot_id ?? seq ?? "t"}-${i}`} className="relative">
                    <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-teal-deep/70 shadow-[0_0_8px_rgba(79,184,176,0.6)]" />
                    <p className="text-sm text-fog-300">
                      {t.summary ?? "—"}
                    </p>
                    {seq != null && (
                      <p className="text-[10px] uppercase tracking-wider text-fog-400">
                        slot #{seq} · {slotsAgo(seq, nowSlot)}
                      </p>
                    )}
                  </li>
                );
              })}
          </ol>
        )}
      </div>

      {/* ---- event log ---------------------------------------------------- */}
      <div className="panel-pad">
        <h3 className="label">On-air log (append-only)</h3>
        <div className="mb-4 flex flex-wrap items-end gap-2">
          <div>
            <label className="label">Kind</label>
            <select
              className="select max-w-[140px]"
              value={evtKind}
              onChange={(e) => setEvtKind(e.target.value as MemoryEventKind)}
            >
              {EVENT_KINDS.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </div>
          <input
            className="input flex-1"
            placeholder="Summary — “took a caller about the brown shoe by the lake”"
            value={evtSummary}
            onChange={(e) => setEvtSummary(e.target.value)}
          />
          <button
            type="button"
            className="btn-teal"
            onClick={() => void appendEvent()}
            disabled={!evtSummary.trim()}
          >
            Append
          </button>
        </div>

        {events.length === 0 ? (
          <p className="text-sm text-fog-400">No events yet.</p>
        ) : (
          <ul className="max-h-64 space-y-1.5 overflow-y-auto">
            {events.map((ev) => (
              <li
                key={ev.id}
                className="flex items-start gap-2 rounded-md border border-ink-500/50 bg-ink-900/50 px-3 py-2 text-sm"
              >
                <span className="chip shrink-0">{ev.kind}</span>
                <span className="min-w-0 flex-1 text-fog-300">
                  {ev.summary ?? "—"}
                </span>
                {ev.slot_id != null && (
                  <span className="chip shrink-0 border-teal-deep/40 text-teal-glow/90">
                    slot {ev.slot_id}
                  </span>
                )}
                <span className="shrink-0 text-[10px] text-fog-400">
                  {ev.created_at}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* ---- advanced: raw JSON edit/PUT ---------------------------------- */}
      <div className="panel-pad">
        <button
          type="button"
          className="flex w-full items-center justify-between text-left"
          onClick={() => setShowAdvanced((v) => !v)}
        >
          <h3 className="label mb-0">Advanced · raw memory state</h3>
          <span className="text-xs text-fog-400">
            {showAdvanced ? "hide ▴" : "edit JSON ▾"}
          </span>
        </button>
        {showAdvanced && (
          <div className="mt-3">
            <p className="mb-2 text-xs text-fog-400">
              The full continuity doc the renderer digests on every script gen.
              Edits here are shallow-merged into the stored state — tune callers,
              bits and threads by hand if the readable view isn't enough.
            </p>
            <textarea
              className="textarea min-h-[260px] font-mono text-xs leading-relaxed"
              value={json}
              spellCheck={false}
              onChange={(e) => setJson(e.target.value)}
            />
            {parseError && (
              <p className="mt-1 text-xs text-signal-red">JSON: {parseError}</p>
            )}
            <div className="mt-3 flex items-center gap-3">
              <button
                type="button"
                className="btn-primary"
                onClick={() => void save()}
              >
                Save memory
              </button>
              <button
                type="button"
                className="btn-ghost"
                onClick={() => void loadMemory()}
              >
                Reload
              </button>
              {saved && <span className="text-sm text-teal-glow">Saved.</span>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
