import { useState } from "react";
import { api } from "../api/client";
import { useRenderStatus } from "../hooks/useRenderStatus";

// Buffer-health meter for the player: how much rendered audio is ready ahead of
// the playhead vs the target, plus a gap-risk warning. Driven by /render/status.
// Also the live/step console: toggle the background render worker (run it "live")
// or step it once by hand. The meter breathes so the air feels alive.

function fmtSecs(s: number): string {
  if (!Number.isFinite(s)) return "—";
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return m > 0 ? `${m}m ${sec}s` : `${sec}s`;
}

export function BufferMeter() {
  const { status, error, refresh } = useRenderStatus(4000);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const toggleWorker = async (running: boolean) => {
    setBusy(true);
    setNote(null);
    try {
      await api.setRenderWorker(running);
      setNote(running ? "Worker live — buffering ahead." : "Worker stopped.");
      await refresh();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Could not toggle worker.");
    } finally {
      setBusy(false);
    }
  };

  const stepOnce = async () => {
    setBusy(true);
    setNote(null);
    try {
      await api.renderTick();
      setNote("Rendered the oldest planned slot.");
      await refresh();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Could not step the renderer.");
    } finally {
      setBusy(false);
    }
  };

  if (error && !status) {
    return (
      <div className="panel-pad text-xs text-fog-400">
        Buffer status unavailable — is the backend running?
      </div>
    );
  }
  if (!status) {
    return (
      <div className="panel-pad text-xs text-fog-400 animate-pulse-soft">
        Reading the signal…
      </div>
    );
  }

  const { buffer, playhead, gap_risk, worker_running } = status;
  const target = Math.max(buffer.target_seconds, 1);
  const pct = Math.min(100, Math.round((buffer.ready_seconds / target) * 100));

  const healthy = !gap_risk && pct >= 40;
  const barColor = gap_risk
    ? "bg-signal-red"
    : pct < 40
      ? "bg-amber-glow"
      : "bg-teal-glow";

  return (
    <div className={`panel-pad ${worker_running && healthy ? "animate-breathe" : ""}`}>
      <div className="mb-2 flex items-center justify-between">
        <span className="label mb-0">Buffer</span>
        <span
          className={`chip ${worker_running ? "tag-on" : ""}`}
          title="Background render worker"
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${
              worker_running
                ? "bg-amber-glow animate-pulse-soft"
                : "bg-fog-400"
            }`}
          />
          {worker_running ? "worker live" : "worker idle"}
        </span>
      </div>

      <div className="h-3 w-full overflow-hidden rounded-full bg-ink-900">
        <div
          className={`h-full ${barColor} transition-all duration-700 ${
            worker_running && healthy ? "animate-breathe" : ""
          }`}
          style={{ width: `${pct}%` }}
        />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs text-fog-400">
        <span>
          {fmtSecs(playhead.ready_ahead_seconds)} ready /{" "}
          {fmtSecs(buffer.target_seconds)} target
        </span>
        <span>
          {buffer.ready_count} ready · {buffer.rendering_count} rendering ·{" "}
          {buffer.planned_count} planned
        </span>
      </div>

      {gap_risk && (
        <div className="mt-2 rounded-md border border-signal-red/40 bg-signal-red/10 px-3 py-1.5 text-xs text-signal-red animate-pulse-soft">
          Gap risk — the fallback bed may take over until a slot is ready.
        </div>
      )}

      {/* live / step console */}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-ink-500/40 pt-3">
        <button
          type="button"
          onClick={() => void toggleWorker(!worker_running)}
          disabled={busy}
          className={worker_running ? "btn-ghost" : "btn-teal"}
          title={
            worker_running
              ? "Stop the background render loop (step manually instead)"
              : "Run the render worker live — keep the buffer full automatically"
          }
        >
          {worker_running ? "■ Stop worker" : "▶ Go live"}
        </button>
        <button
          type="button"
          onClick={() => void stepOnce()}
          disabled={busy}
          className="btn"
          title="Render the oldest planned slot once, by hand"
        >
          ⏵ Step once
        </button>
        {status.current_render_slot_id != null && (
          <span className="chip" title="Slot currently rendering">
            rendering #{status.current_render_slot_id}
          </span>
        )}
      </div>

      {note && <p className="mt-2 text-[11px] text-teal-glow">{note}</p>}
      {status.last_error && (
        <div className="mt-2 truncate text-[11px] text-fog-400/80">
          last error: {status.last_error}
        </div>
      )}
    </div>
  );
}
