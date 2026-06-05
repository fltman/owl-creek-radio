import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import type { InjectionBadge } from "../../api/intent";
import { injectionBadges, intentNote, intentRole } from "../../api/intent";
import type { Slot } from "../../api/types";

// Admin view of the free-running clock wheel: the ordered tail of upcoming slots
// (planned + rendering + ready) by seq, with controls to plan ahead (Director),
// force-render, requeue failed slots, and delete planned/ready/failed slots.
//
// Phase 3: each slot also surfaces its resolved wheel ROLE and any injected
// content the Director folded in — tips, a dedicated song request, owed-shoutout
// memory callbacks — so the free-running Director is visible/demoable here.

const STATUS_STYLE: Record<string, string> = {
  ready: "border-teal-deep/70 bg-teal-deep/20 text-teal-glow",
  rendering: "border-amber-deep/70 bg-amber-deep/20 text-amber-glow",
  planned: "border-ink-500 bg-ink-700/50 text-fog-400",
  failed: "border-signal-red/60 bg-signal-red/10 text-signal-red",
  aired: "border-ink-500 bg-ink-700/30 text-fog-500",
};

// Subtle role chip — the felt rhythm of the wheel (docs/03 §1).
const ROLE_STYLE: Record<string, string> = {
  STATION_ID: "border-fog-400/40 text-fog-300",
  MUSIC: "border-teal-deep/40 text-teal-glow/90",
  TALK: "border-amber-deep/40 text-amber-glow/90",
  NEWS: "border-fog-400/40 text-fog-200",
  WEATHER: "border-fog-400/40 text-fog-200",
  COMMERCIAL: "border-fog-400/40 text-fog-300",
};

// Per-injection-kind accent for the small "what landed here" lines.
const INJECT_STYLE: Record<InjectionBadge["kind"], string> = {
  tip: "border-amber-deep/50 bg-amber-deep/10 text-amber-glow",
  song: "border-teal-deep/50 bg-teal-deep/10 text-teal-glow",
  dedication: "border-teal-deep/40 bg-teal-deep/5 text-teal-glow/90",
  callback: "border-fog-400/40 bg-ink-700/40 text-fog-200",
  bit: "border-fog-400/40 bg-ink-700/40 text-fog-300",
};

interface Props {
  onActivity?: () => void;
  refreshKey?: number;
}

export function ClockWheel({ onActivity, refreshKey = 0 }: Props) {
  const [slots, setSlots] = useState<Slot[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [planning, setPlanning] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.clockWheel();
      // Backend returns { wheel, tail }; the tail is the ordered upcoming slots.
      setSlots(Array.isArray(data?.tail) ? data.tail : []);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "clock-wheel unavailable");
    }
  }, []);

  useEffect(() => {
    void load();
    const t = window.setInterval(load, 5000);
    return () => window.clearInterval(t);
  }, [load, refreshKey]);

  const plan = async () => {
    setPlanning(true);
    setNote(null);
    try {
      const res = await api.directorPlan({ reason: "manual plan-ahead" });
      setNote(
        `Director appended ${res.appended} slot(s) — ${res.planned_total} planned.`,
      );
      await load();
      onActivity?.();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "director plan failed");
    } finally {
      setPlanning(false);
    }
  };

  const renderSlot = async (id: number) => {
    try {
      await api.renderSlot(id);
      setNote(`Force-rendering slot #${id}.`);
      await load();
      onActivity?.();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "render failed");
    }
  };

  const requeue = async (id: number) => {
    try {
      await api.requeueSlot(id);
      await load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "requeue failed");
    }
  };

  const remove = async (id: number) => {
    try {
      await api.deleteSlot(id);
      await load();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "delete failed (already aired?)");
    }
  };

  return (
    <div className="panel-pad">
      <div className="mb-4 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Clock Wheel</h2>
        <div className="flex items-center gap-2">
          <button type="button" className="btn" onClick={() => void load()}>
            ↻ Refresh
          </button>
          <button
            type="button"
            className="btn-primary"
            onClick={() => void plan()}
            disabled={planning}
          >
            {planning ? "Planning…" : "Plan ahead"}
          </button>
        </div>
      </div>

      {error && <p className="mb-3 text-sm text-signal-red">{error}</p>}
      {note && <p className="mb-3 text-sm text-teal-glow">{note}</p>}

      {slots.length === 0 ? (
        <p className="text-sm text-fog-400">
          The wheel is empty. Press “Plan ahead” to let the Director append
          slots to the tail.
        </p>
      ) : (
        <ol className="space-y-2">
          {slots.map((s) => {
            const role = intentRole(s.intent);
            const note = intentNote(s.intent);
            const injected = injectionBadges(s.intent);
            return (
            <li
              key={s.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-ink-500/60 bg-ink-900/50 px-4 py-2.5"
            >
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[11px] text-fog-400">
                    #{s.id} · seq {s.seq}
                  </span>
                  {role && (
                    <span
                      className={`rounded border px-1.5 py-0.5 font-mono text-[9px] uppercase tracking-wider ${
                        ROLE_STYLE[role] ?? "border-fog-400/40 text-fog-300"
                      }`}
                    >
                      {role}
                    </span>
                  )}
                  <span className="text-sm text-fog-200">
                    {s.show_name ?? s.show_type ?? "—"}
                  </span>
                  <span
                    className={`rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider ${
                      STATUS_STYLE[s.status] ?? STATUS_STYLE.planned
                    }`}
                  >
                    {s.status}
                  </span>
                </div>
                {injected.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1.5">
                    {injected.map((b, i) => (
                      <span
                        key={`${b.kind}-${i}`}
                        className={`rounded border px-1.5 py-0.5 text-[10px] ${INJECT_STYLE[b.kind]}`}
                      >
                        {b.label}
                      </span>
                    ))}
                  </div>
                )}
                {note && (
                  <div className="mt-0.5 truncate text-[11px] italic text-fog-400">
                    {note}
                  </div>
                )}
                {s.error && (
                  <div className="mt-0.5 truncate text-[11px] text-signal-red">
                    {s.error}
                  </div>
                )}
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                {(s.status === "planned" || s.status === "failed") && (
                  <button
                    type="button"
                    className="btn-teal"
                    onClick={() => void renderSlot(s.id)}
                  >
                    Render
                  </button>
                )}
                {(s.status === "failed" || s.status === "ready") && (
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void requeue(s.id)}
                  >
                    Requeue
                  </button>
                )}
                {(s.status === "planned" ||
                  s.status === "ready" ||
                  s.status === "failed") && (
                  <button
                    type="button"
                    className="btn-danger"
                    onClick={() => void remove(s.id)}
                  >
                    Delete
                  </button>
                )}
              </div>
            </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
