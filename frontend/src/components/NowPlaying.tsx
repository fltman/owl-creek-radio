import { intentNote, nowPlayingMusic } from "../api/intent";
import type { NowPlaying as NowPlayingDTO } from "../api/types";
import { Visualizer } from "./Visualizer";

// The "on air" card: what's playing now — the show, intent, dedication — with a
// slightly-retro spectrum + VU display standing in for the words (the listener
// hears the script; they don't read it). Four states (PLAN §3.5 gap ladder +
// phase-4 music):
//   - a real MUSIC slot airing an actual track: NOW PLAYING ♪ (vinyl shimmer,
//     song title + dedication);
//   - any other real slot (talk/news/weather/sponsor): ON AIR (red pulse);
//   - an evergreen fallback: COMMUNITY BULLETIN;
//   - the ambient bed: the looping gap bed.

interface Props {
  current: NowPlayingDTO | null;
  loading: boolean;
  playing?: boolean;
  offsetSec?: number;
  durationSec?: number;
  getAnalyser?: () => AnalyserNode | null;
  mode?: "live" | "rewind";
}

const SHOW_LABEL: Record<string, string> = {
  news: "Bulletin",
  weather: "Fog Report",
  commercial: "Sponsor",
  talk: "Talk",
  music_block: "Music",
  station_id: "Ident",
};

function fmt(t: number): string {
  if (!Number.isFinite(t) || t < 0) return "0:00";
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

export function NowPlaying({
  current,
  loading,
  playing = false,
  offsetSec = 0,
  durationSec = 0,
  getAnalyser,
  mode = "live",
}: Props) {
  const rewinding = mode === "rewind";
  if (loading && !current) {
    return (
      <div className="panel-pad animate-pulse-soft text-fog-400">
        Tuning in to KOWL…
      </div>
    );
  }

  if (!current) {
    return (
      <div className="panel-pad text-fog-400">
        KOWL is between transmissions — the tower hums out in the dark. Press
        play to bring up the signal.
      </div>
    );
  }

  const isFallback = current.is_fallback;
  // An evergreen is a finite station bulletin bridging a gap; the bed is the
  // plain looping ambient gap fill. (Absent fallback_kind → treat as the bed.)
  const isEvergreen = isFallback && current.fallback_kind === "evergreen";
  const isBed = isFallback && !isEvergreen;

  // Phase 4 — a real slot airing an actual song. Funnel the payload + intent
  // through the shared resolver so the music card only appears when there's a
  // real track to name (a bare music_block of DJ talk stays ON AIR).
  const music = nowPlayingMusic({
    ...current,
    intent: current.intent,
    show_type: current.show_type,
  });
  const isMusic = !isFallback && music.hasMusic;

  const showLabel = current.show_type
    ? (SHOW_LABEL[current.show_type] ?? current.show_type)
    : isEvergreen
      ? "Community"
      : isBed
        ? "Fallback bed"
        : "—";

  const remaining =
    durationSec > 0 ? Math.max(0, durationSec - offsetSec) : null;

  // ---- NOW PLAYING ♪ — a real slot airing an actual song -------------------
  if (isMusic) {
    const title =
      music.title ??
      (music.isStationId ? "Station ident" : current.show_name ?? "Now spinning");
    const subline = [music.artist, music.mood].filter(Boolean).join(" · ");
    return (
      <div className="panel relative overflow-hidden p-6 shadow-glow-teal ring-1 ring-teal-glow/25 transition-shadow duration-700">
        {/* slow amber→teal drifting glow + a shimmer sweep — the warm hum of a
            record at the bottom of the night, distinct from the on-air red. */}
        <div
          className="pointer-events-none absolute inset-0 animate-drift"
          style={{
            backgroundImage:
              "radial-gradient(45% 60% at 25% 25%, rgba(230,162,74,0.10), transparent 70%)," +
              "radial-gradient(45% 60% at 80% 80%, rgba(79,184,176,0.10), transparent 70%)",
          }}
        />
        <div className="pointer-events-none absolute inset-y-0 left-0 w-1/3 -skew-x-12 animate-shimmer bg-gradient-to-r from-transparent via-teal-glow/10 to-transparent" />
        <div className="relative flex items-start gap-5">
          {/* turning vinyl */}
          <div className="relative mt-1 hidden shrink-0 sm:block" aria-hidden="true">
            <div className="animate-spin-slow h-20 w-20 rounded-full bg-[radial-gradient(circle_at_center,#141b22_0,#070a0d_60%)] ring-1 ring-ink-500/70 shadow-inner">
              <div className="absolute inset-1 rounded-full ring-1 ring-ink-500/40" />
              <div className="absolute inset-3 rounded-full ring-1 ring-ink-500/30" />
              <div className="absolute inset-5 rounded-full ring-1 ring-ink-500/20" />
              <div className="absolute left-1/2 top-1/2 h-7 w-7 -translate-x-1/2 -translate-y-1/2 rounded-full bg-amber-deep/60 ring-1 ring-amber-glow/40">
                <div className="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-ink-900" />
              </div>
            </div>
          </div>

          <div className="min-w-0 flex-1">
            <div className="mb-2 flex flex-wrap items-center gap-3">
              <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.3em] text-teal-glow">
                <span aria-hidden="true" className="animate-pulse-soft">
                  {rewinding ? "⟲" : "♪"}
                </span>
                {rewinding
                  ? "Earlier Tonight"
                  : music.isStationId
                    ? "Station Ident"
                    : "Now Playing"}
              </span>
              <span className="chip">{music.isStationId ? "Ident" : "Music"}</span>
              {current.seq != null && (
                <span className="chip">seq {current.seq}</span>
              )}
              <span className="ml-auto font-mono text-[11px] tabular-nums text-fog-400">
                {fmt(offsetSec)}
                {remaining != null && (
                  <span className="text-fog-400/60"> · −{fmt(remaining)}</span>
                )}
              </span>
            </div>

            <h2 className="truncate text-2xl font-semibold text-fog-200">
              {title}
            </h2>
            {subline && (
              <p className="mt-0.5 truncate text-sm text-fog-400">{subline}</p>
            )}

            {/* the dedication — "for <caller>" — only when this song answers a
                listener's request. The heart of phase 4 made visible. */}
            {music.dedication && (
              <p className="mt-3 inline-flex items-center gap-2 rounded-md border border-amber-deep/40 bg-amber-deep/10 px-3 py-1 text-sm italic text-amber-glow/90">
                <span aria-hidden="true">✦</span> for {music.dedication}
              </p>
            )}

            {/* the DJ's intro/back-announce, if the Director left a note */}
            {intentNote(current.intent) && (
              <p className="mt-3 text-sm italic text-fog-300">
                {intentNote(current.intent)}
              </p>
            )}

            {/* the retro display, in place of the script */}
            <Visualizer playing={playing} accent="teal" getAnalyser={getAnalyser} />

            {current.show_name && !music.isStationId && (
              <p className="mt-3 text-[11px] uppercase tracking-widest text-fog-400/70">
                {current.show_name}
              </p>
            )}
          </div>
        </div>
      </div>
    );
  }

  // Glow: ON AIR amber while sounding; the bed glows a dim red; an evergreen
  // bulletin gets a subtler teal ring.
  const glowClass = isBed
    ? "ring-1 ring-signal-red/30"
    : isEvergreen
      ? "ring-1 ring-teal-glow/25"
      : playing
        ? "ring-1 ring-amber-glow/25 shadow-glow"
        : "ring-1 ring-ink-500/40";

  return (
    <div className={`panel relative overflow-hidden p-6 transition-shadow duration-700 ${glowClass}`}>
      {/* faint drifting glow behind the on-air card */}
      <div
        className="pointer-events-none absolute inset-0 animate-drift"
        style={{
          backgroundImage: `radial-gradient(40% 60% at 30% 20%, ${
            isEvergreen
              ? "rgba(79,184,176,0.08)"
              : isBed
                ? "rgba(196,73,63,0.08)"
                : "rgba(230,162,74,0.08)"
          }, transparent 70%)`,
        }}
      />
      <div className="relative">
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <span
            className={`flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.3em] ${
              rewinding
                ? "text-amber-glow/90"
                : isEvergreen
                  ? "text-teal-glow/80"
                  : isBed
                    ? "text-fog-400"
                    : "text-signal-red"
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                rewinding
                  ? "bg-amber-glow/80"
                  : isEvergreen
                    ? "bg-teal-glow/70 animate-pulse-soft"
                    : isBed
                      ? "bg-fog-400"
                      : "bg-signal-red animate-pulse-soft"
              }`}
            />
            {rewinding
              ? "Earlier Tonight"
              : isEvergreen
                ? "Community Bulletin"
                : isBed
                  ? "Fallback bed"
                  : "On Air"}
          </span>
          <span className="chip">{showLabel}</span>
          {current.seq != null && !isFallback && (
            <span className="chip">seq {current.seq}</span>
          )}
          <span className="ml-auto font-mono text-[11px] tabular-nums text-fog-400">
            {fmt(offsetSec)}
            {remaining != null && (
              <span className="text-fog-400/60"> · −{fmt(remaining)}</span>
            )}
          </span>
        </div>

        <h2 className="mb-1 text-2xl font-semibold text-fog-200">
          {current.show_name ??
            (isEvergreen
              ? "A word from around Glassfall"
              : isBed
                ? "The fog carries the signal"
                : "Owl Creek Radio")}
        </h2>

        {intentNote(current.intent) && (
          <p className="mb-3 text-sm italic text-amber-glow/90">
            {intentNote(current.intent)}
          </p>
        )}

        {isEvergreen && (
          <p className="text-sm text-fog-400">
            A standing notice from around Glassfall, read while the next segment
            finishes rendering. It plays through once, then the night picks back
            up on its own.
          </p>
        )}

        {isBed && (
          <p className="text-sm text-fog-400">
            Holding the air with the evergreen bed while the next segment
            renders. It will pick up on its own — the dial stays warm.
          </p>
        )}

        {/* the retro display, in place of the script */}
        <Visualizer playing={playing} accent="amber" getAnalyser={getAnalyser} />
      </div>
    </div>
  );
}
