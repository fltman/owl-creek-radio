import { useEffect, useMemo, useState } from "react";
import { intentNote, nowPlayingMusic } from "../api/intent";
import type { NowPlaying as NowPlayingDTO } from "../api/types";

// The "on air" card: what's playing now, with the show, intent, a one-line
// drifting ticker of the script, and the generated script so you can read along
// with the night. Four states (PLAN §3.5 gap ladder + phase-4 music):
//   - a real MUSIC slot airing an actual track: NOW PLAYING ♪ — a slow vinyl /
//     amber-teal shimmer card naming the song (title, mood/artist) and, for a
//     listener's request, the "for <caller>" dedication. Visually distinct from
//     a talk ON AIR segment (no red on-air pulse, a turning record instead).
//   - any other real slot (talk/news/weather/sponsor, or a music_block of pure
//     DJ talk with no resolved track): ON AIR (red pulse + amber glow).
//   - an evergreen fallback (fallback_kind:"evergreen"): COMMUNITY BULLETIN — a
//     finite station-voiced Glassfall announcement bridging a buffer gap. Its
//     own label + a subtler teal indicator (not the ON AIR glow), with the
//     bulletin's title + script excerpt; clearly station filler, not a show.
//   - the ambient bed (fallback_kind:"bed" / absent): the looping gap bed.

interface Props {
  current: NowPlayingDTO | null;
  loading: boolean;
  playing?: boolean;
  offsetSec?: number;
  durationSec?: number;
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

// A slot's script may arrive as a plain string, a structured LLM script object
// ({segment_title, timeline:[{kind:"speech", text}]}), or null. Normalize to
// readable prose so the UI never calls string methods on (or renders) a non-string.
function scriptToText(script: unknown): string {
  if (script == null) return "";
  if (typeof script === "string") return script;
  if (typeof script === "object") {
    const s = script as Record<string, unknown>;
    if (Array.isArray(s.timeline)) {
      return (s.timeline as Array<Record<string, unknown>>)
        .filter((it) => it && it.kind === "speech" && typeof it.text === "string")
        .map((it) => it.text as string)
        .join(" ");
    }
    if (typeof s.segment_title === "string") return s.segment_title as string;
    try {
      return JSON.stringify(script);
    } catch {
      return "";
    }
  }
  return String(script);
}

// Flatten a script to plain readable prose — strip emotion tags + speaker
// markup so it reads as a whisper, not a screenplay.
function flatten(script: string): string {
  return script
    .replace(/\[[^\]]*\]/g, " ") // [hushed], [warm], … emotion tags
    .replace(/^[A-Z][A-Za-z .'-]{0,24}:/gm, " ") // "Dale:" speaker labels
    .replace(/\s+/g, " ")
    .trim();
}

// A single drifting line lifted from the script for the eerie ticker.
function tickerLine(script: string | null): string {
  if (!script) return "";
  return flatten(script).slice(0, 240);
}

// A short, bounded excerpt of an evergreen bulletin for the community-filler
// card — flattened, cut on a word boundary near ~320 chars with an ellipsis.
function excerptLine(script: string | null): string {
  if (!script) return "";
  const flat = flatten(script);
  if (flat.length <= 320) return flat;
  const cut = flat.slice(0, 320);
  const lastSpace = cut.lastIndexOf(" ");
  return `${(lastSpace > 200 ? cut.slice(0, lastSpace) : cut).trimEnd()}…`;
}

export function NowPlaying({
  current,
  loading,
  playing = false,
  offsetSec = 0,
  durationSec = 0,
}: Props) {
  // Keep the ticker text stable per-slot so it doesn't re-mount each tick.
  const [ticker, setTicker] = useState("");
  // Key on slot_id AND the script itself: evergreen fallbacks all share id:-1,
  // so without the script in the key the ticker/excerpt would go stale when one
  // bulletin hands to the next.
  const scriptText = scriptToText(current?.script);
  const scriptKey = `${current?.slot_id ?? "none"}::${scriptText}`;
  const line = useMemo(() => tickerLine(scriptText), [scriptKey]);
  const excerpt = useMemo(() => excerptLine(scriptText), [scriptKey]);
  useEffect(() => setTicker(line), [line]);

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
        Dead air. Nothing on the wire yet — plan a slot in Admin, or press play
        to drain the queue.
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
              {/* concentric grooves */}
              <div className="absolute inset-1 rounded-full ring-1 ring-ink-500/40" />
              <div className="absolute inset-3 rounded-full ring-1 ring-ink-500/30" />
              <div className="absolute inset-5 rounded-full ring-1 ring-ink-500/20" />
              {/* amber label + spindle */}
              <div className="absolute left-1/2 top-1/2 h-7 w-7 -translate-x-1/2 -translate-y-1/2 rounded-full bg-amber-deep/60 ring-1 ring-amber-glow/40">
                <div className="absolute left-1/2 top-1/2 h-1.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-ink-900" />
              </div>
            </div>
          </div>

          <div className="min-w-0 flex-1">
            <div className="mb-2 flex flex-wrap items-center gap-3">
              <span className="flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.3em] text-teal-glow">
                <span aria-hidden="true" className="animate-pulse-soft">
                  ♪
                </span>
                {music.isStationId ? "Station Ident" : "Now Playing"}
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

            {/* the Roadhouse Hour spoken connective tissue, scrollable */}
            {scriptText && (
              <div className="mt-4 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-lg border border-ink-500/60 bg-ink-900/60 p-4 text-sm leading-relaxed text-fog-300">
                {scriptText}
              </div>
            )}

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
  // bulletin gets a subtler teal ring — present but quieter than ON AIR, so it
  // reads as station filler rather than a live show.
  const glowClass = isBed
    ? "ring-1 ring-signal-red/30"
    : isEvergreen
      ? "ring-1 ring-teal-glow/25"
      : playing
        ? "ring-1 ring-amber-glow/25 shadow-glow"
        : "ring-1 ring-ink-500/40";

  return (
    <div className={`panel relative overflow-hidden p-6 transition-shadow duration-700 ${glowClass}`}>
      {/* faint drifting glow behind the on-air card — amber on air, teal for a
          community bulletin, dim red under the ambient bed. */}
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
              isEvergreen
                ? "text-teal-glow/80"
                : isBed
                  ? "text-fog-400"
                  : "text-signal-red"
            }`}
          >
            <span
              className={`h-2 w-2 rounded-full ${
                isEvergreen
                  ? "bg-teal-glow/70 animate-pulse-soft"
                  : isBed
                    ? "bg-fog-400"
                    : "bg-signal-red animate-pulse-soft"
              }`}
            />
            {isEvergreen
              ? "Community Bulletin"
              : isBed
                ? "Fallback bed"
                : "On Air"}
          </span>
          <span className="chip">{showLabel}</span>
          {current.seq != null && !isFallback && (
            <span className="chip">seq {current.seq}</span>
          )}
          {/* elapsed / remaining readout */}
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

        {/* drifting one-line ticker of the current script — a whisper across the
            bottom of the card. Shown for real slots and evergreen bulletins
            (both have a script); hidden for the wordless ambient bed. */}
        {ticker && !isBed && (
          <div className="mt-3 overflow-hidden rounded-md border border-ink-500/40 bg-ink-900/50">
            <div className="ticker-track whitespace-nowrap py-1.5 font-mono text-[11px] tracking-wide text-teal-glow/70">
              <span className="px-6">{ticker}</span>
              <span className="px-6" aria-hidden="true">
                {ticker}
              </span>
            </div>
          </div>
        )}

        {/* Real-slot read-along: the full generated script, scrollable. */}
        {scriptText && !isFallback && (
          <div className="mt-4 max-h-56 overflow-y-auto whitespace-pre-wrap rounded-lg border border-ink-500/60 bg-ink-900/60 p-4 text-sm leading-relaxed text-fog-300">
            {scriptText}
          </div>
        )}

        {/* Evergreen bulletin: a short, bounded excerpt in a quieter teal-edged
            box so it reads as a standing community notice, not a show script. */}
        {isEvergreen && excerpt && (
          <blockquote className="mt-4 rounded-lg border border-teal-deep/50 bg-ink-900/50 p-4 text-sm leading-relaxed text-fog-300">
            <span className="text-teal-glow/60">“</span>
            {excerpt}
            <span className="text-teal-glow/60">”</span>
          </blockquote>
        )}
      </div>
    </div>
  );
}
