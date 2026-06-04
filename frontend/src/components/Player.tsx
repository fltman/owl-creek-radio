import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { PlayheadControls } from "../hooks/usePlayhead";
import type { Show } from "../api/types";
import { NowPlaying } from "./NowPlaying";

// The transport: the single <audio> element (driven by usePlayhead) plus play /
// pause / skip controls, a scrub readout, and the "Render & play this show now"
// shortcut that demonstrates the whole core loop in one click.

function fmt(t: number): string {
  if (!Number.isFinite(t) || t < 0) return "0:00";
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

interface Props {
  playhead: PlayheadControls;
  onActivity?: () => void;
}

export function Player({ playhead, onActivity }: Props) {
  const {
    audioRef,
    prefetchRef,
    current,
    playing,
    offsetSec,
    durationSec,
    volume,
    loading,
    error,
    toggle,
    skip,
    reload,
    setVolume,
  } = playhead;

  const [shows, setShows] = useState<Show[]>([]);
  const [pickShow, setPickShow] = useState<number | "">("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    api
      .listShows(true)
      .then((s) => {
        setShows(s);
        if (s.length && pickShow === "") setPickShow(s[0].id);
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Core-loop demo: insert a manual slot for the chosen show at the tail, force
  // a render, then reload the playhead so the player drains it next.
  const renderAndPlay = async () => {
    if (pickShow === "") return;
    setBusy(true);
    setNote(null);
    try {
      const slot = await api.createSlot({
        show_id: pickShow,
        intent: "Manual: render and play this show now.",
      });
      await api.renderSlot(slot.id);
      setNote(
        `Queued slot #${slot.id} and kicked the renderer. It'll play once ready — buffer meter shows progress.`,
      );
      onActivity?.();
    } catch (e) {
      setNote(e instanceof Error ? e.message : "Could not queue the slot.");
    } finally {
      setBusy(false);
    }
  };

  const pct =
    durationSec > 0 ? Math.min(100, (offsetSec / durationSec) * 100) : 0;

  return (
    <div className="space-y-4">
      <NowPlaying
        current={current}
        loading={loading}
        playing={playing}
        offsetSec={offsetSec}
        durationSec={durationSec}
      />

      {/* the actual audio element the hook drives */}
      <audio ref={audioRef} preload="auto" className="hidden" />
      {/* hidden secondary element: warms the NEXT ready slot so the boundary
          swap is gapless. Muted + never played; only its buffer is used. */}
      <audio ref={prefetchRef} preload="auto" muted className="hidden" />

      <div className="panel-pad">
        {/* scrubber readout (free-running; we don't allow seeking the queue) */}
        <div className="mb-3 flex items-center gap-3 text-xs text-fog-400">
          <span className="tabular-nums">{fmt(offsetSec)}</span>
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-900">
            <div
              className="h-full bg-amber-glow/70 transition-all duration-300"
              style={{ width: `${pct}%` }}
            />
          </div>
          <span className="tabular-nums">{fmt(durationSec)}</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={toggle}
            className="btn-primary min-w-[120px]"
            disabled={loading}
          >
            {playing ? "⏸ Pause" : "▶ Play"}
          </button>
          <button type="button" onClick={skip} className="btn">
            ⏭ Skip
          </button>
          <button type="button" onClick={reload} className="btn-ghost">
            ↻ Retune
          </button>

          {/* volume — persisted; applies live to the sounding element */}
          <label className="ml-auto flex items-center gap-2 text-fog-400">
            <span aria-hidden="true" className="text-sm">
              {volume === 0 ? "🔇" : volume < 0.5 ? "🔈" : "🔊"}
            </span>
            <input
              type="range"
              min={0}
              max={1}
              step={0.01}
              value={volume}
              onChange={(e) => setVolume(Number(e.target.value))}
              aria-label="Volume"
              className="accent-amber-glow h-1.5 w-28 cursor-pointer"
            />
          </label>

          {current?.is_fallback && (
            <span className="chip tag-on animate-pulse-soft">
              {current.fallback_kind === "evergreen"
                ? "community bulletin"
                : "on fallback bed"}
            </span>
          )}
        </div>

        {error && (
          <p className="mt-3 text-sm text-signal-red">
            {error}
            {error.toLowerCase().includes("block") && (
              <span className="text-fog-400">
                {" "}
                — press Play to grant audio.
              </span>
            )}
          </p>
        )}
      </div>

      {/* Render & play this show now — the one-click core-loop demo */}
      <div className="panel-pad">
        <h3 className="label">Render &amp; play a show now</h3>
        <div className="flex flex-wrap items-center gap-2">
          <select
            className="select max-w-xs"
            value={pickShow}
            onChange={(e) =>
              setPickShow(e.target.value ? Number(e.target.value) : "")
            }
          >
            {shows.length === 0 && <option value="">No shows yet</option>}
            {shows.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.type})
              </option>
            ))}
          </select>
          <button
            type="button"
            onClick={() => void renderAndPlay()}
            disabled={busy || pickShow === ""}
            className="btn-teal"
          >
            {busy ? "Queuing…" : "Render & play now"}
          </button>
        </div>
        {note && <p className="mt-2 text-xs text-teal-glow">{note}</p>}
      </div>
    </div>
  );
}
