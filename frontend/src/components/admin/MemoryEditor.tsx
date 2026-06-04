import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { MemoryEventKind, StationMemoryEvent } from "../../api/types";

// Edit the station_memory continuity doc (raw JSON state) and view/append the
// append-only event log. The renderer reads this on every script gen, and the
// post-air hook writes events — here we expose it for inspection and tuning.

const EVENT_KINDS: MemoryEventKind[] = ["aired", "caller", "note", "request"];

export function MemoryEditor() {
  const [json, setJson] = useState("{}");
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const [events, setEvents] = useState<StationMemoryEvent[]>([]);
  const [evtKind, setEvtKind] = useState<MemoryEventKind>("note");
  const [evtSummary, setEvtSummary] = useState("");

  const loadMemory = useCallback(async () => {
    try {
      const mem = await api.getMemory();
      setJson(JSON.stringify(mem.state ?? {}, null, 2));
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

  useEffect(() => {
    void loadMemory();
    void loadEvents();
  }, [loadMemory, loadEvents]);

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
      setUpdatedAt(mem.updated_at);
      setJson(JSON.stringify(mem.state ?? parsed, null, 2));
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

  return (
    <div className="space-y-4">
      <div className="panel-pad">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Station Memory</h2>
          {updatedAt && (
            <span className="text-[11px] text-fog-400">updated {updatedAt}</span>
          )}
        </div>
        <p className="mb-2 text-xs text-fog-400">
          Continuity state (callers, running bits, recent threads, pending) read
          by the renderer on every script generation.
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
        {error && <p className="mt-1 text-xs text-signal-red">{error}</p>}
        <div className="mt-3 flex items-center gap-3">
          <button type="button" className="btn-primary" onClick={() => void save()}>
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

      <div className="panel-pad">
        <h3 className="label">Event log (append-only)</h3>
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
                <span className="shrink-0 text-[10px] text-fog-400">
                  {ev.created_at}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
