import type { PlayheadControls } from "../hooks/usePlayhead";
import { NowPlaying } from "./NowPlaying";

// The transport: the two crossfading live decks + a dedicated rewind deck
// (driven by usePlayhead), play / pause / skip / retune, ⏮ rewind, and — when
// replaying an earlier segment — a "Return to live" control. Listener-facing.

function fmt(t: number): string {
  if (!Number.isFinite(t) || t < 0) return "0:00";
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

interface Props {
  playhead: PlayheadControls;
}

export function Player({ playhead }: Props) {
  const {
    deckARef,
    deckBRef,
    rewindElRef,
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
    getAnalyser,
    getRewindAnalyser,
    mode,
    history,
    rewindPrev,
    rewindNext,
    returnToLive,
  } = playhead;

  const rewinding = mode === "rewind";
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
        getAnalyser={rewinding ? getRewindAnalyser : getAnalyser}
        mode={mode}
      />

      {/* Two alternating live decks (A/B crossfade) + a dedicated rewind deck (R)
          for replaying aired segments. All hidden; only their audio is used. */}
      <audio ref={deckARef} preload="auto" className="hidden" />
      <audio ref={deckBRef} preload="auto" className="hidden" />
      <audio ref={rewindElRef} preload="auto" className="hidden" />

      <div className="panel-pad">
        {/* position readout (live: where the broadcast is; rewind: the replay) */}
        <div className="mb-3 flex items-center gap-3 text-xs text-fog-400">
          <span className="tabular-nums">{fmt(offsetSec)}</span>
          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-900">
            <div
              className={`h-full ${rewinding ? "bg-teal-glow/70" : "bg-amber-glow/70"} transition-all duration-300`}
              style={{ width: `${pct}%` }}
            />
          </div>
          <span className="tabular-nums">{fmt(durationSec)}</span>
        </div>

        {rewinding && (
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <span className="chip tag-on">⟲ earlier tonight</span>
            <button
              type="button"
              onClick={returnToLive}
              className="btn-primary"
              title="Rejoin the live broadcast"
            >
              ● Return to live
            </button>
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={toggle}
            className="btn-primary min-w-[120px]"
            disabled={loading}
          >
            {playing ? "⏸ Pause" : "▶ Play"}
          </button>

          <button
            type="button"
            onClick={rewindPrev}
            className="btn"
            disabled={history.length === 0}
            title="Earlier segment"
          >
            ⏮ Back
          </button>

          {rewinding ? (
            <button
              type="button"
              onClick={rewindNext}
              className="btn"
              title="Newer segment (toward live)"
            >
              ⏭ Forward
            </button>
          ) : (
            <>
              <button type="button" onClick={skip} className="btn">
                ⏭ Skip
              </button>
              <button type="button" onClick={reload} className="btn-ghost">
                ↻ Retune
              </button>
            </>
          )}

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

          {!rewinding && current?.is_fallback && (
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
              <span className="text-fog-400"> — press Play to grant audio.</span>
            )}
          </p>
        )}
      </div>
    </div>
  );
}
