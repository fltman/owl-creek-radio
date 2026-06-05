import type { PlayheadControls } from "../hooks/usePlayhead";

// "Earlier tonight": the recently-aired segments (newest first), each clickable
// to replay it from the cache. The row being replayed is highlighted; clicking
// any row drops into rewind mode (the transport then shows "Return to live").

function localTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

interface Props {
  playhead: PlayheadControls;
}

export function EarlierTonight({ playhead }: Props) {
  const { history, enterHistory, rewindIndex, mode } = playhead;

  return (
    <div className="panel-pad">
      <h3 className="label">Earlier tonight</h3>
      {history.length === 0 ? (
        <p className="text-xs text-fog-400">
          Nothing's aired yet — the night is young.
        </p>
      ) : (
        <ol className="space-y-2">
          {history.map((h, i) => {
            const active = mode === "rewind" && rewindIndex === i;
            return (
              <li key={h.slot_id}>
                <button
                  type="button"
                  onClick={() => enterHistory(h.slot_id)}
                  className={`w-full rounded-lg border px-3 py-2 text-left transition ${
                    active
                      ? "border-amber-deep/70 bg-amber-deep/15 shadow-glow"
                      : "border-ink-500/50 bg-ink-900/50 hover:bg-ink-700/50"
                  }`}
                  title="Replay this segment"
                >
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="truncate text-sm text-fog-200">
                        {h.recap || h.show_name || "A segment"}
                      </div>
                      <div className="mt-0.5 truncate text-[11px] text-fog-400">
                        {h.show_name}
                        {h.aired_at ? ` · ${localTime(h.aired_at)}` : ""}
                      </div>
                    </div>
                    <span
                      aria-hidden="true"
                      className={`shrink-0 text-sm ${active ? "text-amber-glow animate-pulse-soft" : "text-fog-400/50"}`}
                    >
                      {active ? "▶" : "⟲"}
                    </span>
                  </div>
                </button>
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
