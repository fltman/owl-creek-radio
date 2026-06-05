import { useEffect, useState } from "react";
import { api } from "../api/client";
import { injectionBadges, intentNote, intentTrackTitle } from "../api/intent";
import type { ComingUpItem } from "../api/types";

// The queued track title for an upcoming slot, preferring the backend's
// top-level join, falling back to the slot intent. Null when none.
function comingTrackTitle(it: ComingUpItem): string | null {
  const top =
    typeof it.track_title === "string" && it.track_title.trim()
      ? it.track_title.trim()
      : null;
  return top ?? intentTrackTitle(it.intent);
}

// The "coming up next" rail (player side): the next few not-yet-aired slots by
// seq, with their render status. Polls /player/coming-up.

// Listener-facing status: a song that's rendered is "cued", anything still being
// prepared is just "coming up" — none of the operator vocabulary (rendering /
// planned / failed) leaks to the one person listening.
const STATUS_STYLE: Record<string, string> = {
  ready: "border-teal-deep/70 bg-teal-deep/20 text-teal-glow",
  rendering: "border-ink-500 bg-ink-700/50 text-fog-400",
  planned: "border-ink-500 bg-ink-700/50 text-fog-400",
  failed: "border-ink-500 bg-ink-700/50 text-fog-400",
  aired: "border-ink-500 bg-ink-700/30 text-fog-400",
};

const STATUS_LABEL: Record<string, string> = {
  ready: "cued",
  rendering: "coming up",
  planned: "coming up",
  failed: "coming up",
  aired: "aired",
};

interface Props {
  limit?: number;
  // bump this to force a refresh after an action elsewhere (e.g. render-now)
  refreshKey?: number;
}

export function ComingUp({ limit = 6, refreshKey = 0 }: Props) {
  const [items, setItems] = useState<ComingUpItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await api.comingUp(limit);
        if (alive) {
          setItems(data);
          setError(null);
        }
      } catch (e) {
        if (alive)
          setError(e instanceof Error ? e.message : "coming-up unavailable");
      }
    };
    void load();
    const t = window.setInterval(load, 5000);
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [limit, refreshKey]);

  return (
    <div className="panel-pad">
      <h3 className="label">Coming up</h3>
      {error && items.length === 0 && (
        <p className="text-xs text-fog-400">{error}</p>
      )}
      {items.length === 0 && !error && (
        <p className="text-xs text-fog-400">
          Quiet on the dial for a moment — the night is still being written.
        </p>
      )}
      <ol className="space-y-2">
        {items.map((it, i) => (
          <li
            key={it.slot_id ?? it.seq ?? i}
            className="flex items-center justify-between gap-3 rounded-lg border border-ink-500/50 bg-ink-900/50 px-3 py-2"
          >
            <div className="min-w-0">
              <div className="truncate text-sm text-fog-200">
                {it.show_name ?? it.show_type ?? "Untitled slot"}
              </div>
              {comingTrackTitle(it) && (
                <div className="mt-0.5 flex items-center gap-1.5 truncate text-[12px] text-teal-glow/90">
                  <span aria-hidden="true" className="text-teal-glow/70">
                    ♪
                  </span>
                  <span className="truncate">{comingTrackTitle(it)}</span>
                </div>
              )}
              {injectionBadges(it.intent).length > 0 && (
                <div className="mt-0.5 flex flex-wrap gap-1">
                  {injectionBadges(it.intent).map((b, i) => (
                    <span
                      key={`${b.kind}-${i}`}
                      className="rounded border border-amber-deep/40 bg-amber-deep/10 px-1 py-0.5 text-[10px] text-amber-glow/90"
                    >
                      {b.label}
                    </span>
                  ))}
                </div>
              )}
              {intentNote(it.intent) && (
                <div className="truncate text-[11px] italic text-fog-400">
                  {intentNote(it.intent)}
                </div>
              )}
            </div>
            <span
              className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider ${
                STATUS_STYLE[it.status] ?? STATUS_STYLE.planned
              }`}
            >
              {STATUS_LABEL[it.status] ?? "coming up"}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
