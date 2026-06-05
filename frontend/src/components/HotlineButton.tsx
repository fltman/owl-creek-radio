import type { HotlineState, HotlineStatus } from "../hooks/useHotline";

// The hotline: an in-browser WebRTC voice session with the KOWL switchboard
// (an ElevenLabs Conversational AI agent). The caller leaves a tip, requests a
// song, or sends a shoutout; the agent fires a client tool that posts to
// /api/hotline/client-tool, and we surface what it captured in real time.
//
// Gracefully disabled (with a clear, link-to-the-docs message) when no
// VITE_ELEVENLABS_AGENT_ID is configured — the button never crashes without one.

// --- per-state presentation --------------------------------------------------
// Each call state gets its own dial label, supporting line, and switchboard
// glow. `dialClass` drives the circular call button's animation/colour.
interface StatePresentation {
  dialClass: string;
  dialGlyph: string;
  caption: string;
  /** Short status pill text (uppercase), or null to hide the pill. */
  pill: string | null;
  pillClass: string;
}

const DIAL_BASE =
  "relative flex h-16 w-16 shrink-0 items-center justify-center rounded-full " +
  "border text-2xl transition-all duration-300 outline-none " +
  "focus-visible:ring-2 focus-visible:ring-amber-glow/60 " +
  "disabled:cursor-not-allowed";

function present(status: HotlineStatus): StatePresentation {
  switch (status) {
    case "requesting-mic":
      return {
        dialClass:
          "border-amber-deep/70 bg-amber-deep/20 text-amber-glow animate-ring",
        dialGlyph: "🎙",
        caption: "Allow microphone access to open the line…",
        pill: "mic",
        pillClass: "border-amber-deep/60 bg-amber-deep/20 text-amber-glow",
      };
    case "connecting":
      return {
        dialClass:
          "border-teal-deep/70 bg-teal-deep/25 text-teal-glow animate-ring",
        dialGlyph: "☎",
        caption: "Connecting you to the switchboard…",
        pill: "dialling",
        pillClass: "border-teal-deep/60 bg-teal-deep/20 text-teal-glow",
      };
    case "listening":
      return {
        dialClass:
          "border-signal-red/60 bg-signal-red/15 text-signal-red animate-live",
        dialGlyph: "✕",
        caption: "You're on the line — speak up, then hang up when you're done.",
        pill: "listening",
        pillClass: "border-teal-deep/60 bg-teal-deep/20 text-teal-glow",
      };
    case "speaking":
      return {
        dialClass:
          "border-signal-red/60 bg-signal-red/15 text-signal-red animate-live",
        dialGlyph: "✕",
        caption: "The host is talking…",
        pill: "host speaking",
        pillClass:
          "border-amber-deep/60 bg-amber-deep/20 text-amber-glow animate-pulse-soft",
      };
    case "mic-denied":
      return {
        dialClass:
          "border-signal-red/50 bg-ink-900/60 text-signal-red animate-dial",
        dialGlyph: "🎙",
        caption: "We couldn't reach your microphone.",
        pill: "no mic",
        pillClass: "border-signal-red/50 bg-signal-red/10 text-signal-red",
      };
    case "error":
      return {
        dialClass:
          "border-signal-red/50 bg-ink-900/60 text-signal-red animate-dial",
        dialGlyph: "↻",
        caption: "The line dropped. Give it another try.",
        pill: "dropped",
        pillClass: "border-signal-red/50 bg-signal-red/10 text-signal-red",
      };
    case "ended":
      return {
        dialClass:
          "border-amber-deep/70 bg-amber-deep/15 text-amber-glow animate-dial",
        dialGlyph: "☎",
        caption: "Call ended — thanks for ringing in. Call again anytime.",
        pill: null,
        pillClass: "",
      };
    case "idle":
    default:
      return {
        dialClass:
          "border-amber-deep/70 bg-amber-deep/15 text-amber-glow animate-dial " +
          "hover:bg-amber-deep/30",
        dialGlyph: "☎",
        caption: "Leave a tip, request a song, or send a shoutout.",
        pill: null,
        pillClass: "",
      };
  }
}

const CAPTURE_GLYPH: Record<string, string> = {
  add_song_request: "♪",
  add_tip: "✎",
  add_shoutout: "✶",
};

// The hotline session is owned by PlayerPage (one conversation instance, so a
// live call can also duck the broadcast) and passed in here.
export function HotlineButton({ hotline }: { hotline: HotlineState }) {
  // --- not configured: a clear, non-crashing explainer ----------------------
  if (!hotline.configured) {
    return (
      <div className="panel-pad">
        <div className="mb-2 flex items-center gap-3">
          <span
            aria-hidden="true"
            className="flex h-10 w-10 items-center justify-center rounded-full border border-ink-500 bg-ink-900/60 text-lg text-fog-400"
          >
            ☎
          </span>
          <h3 className="label mb-0">Hotline</h3>
        </div>
        <p className="text-sm text-fog-300">
          The switchboard is dark — no operator on duty yet.
        </p>
        <p className="mt-2 text-xs text-fog-400">
          To open the line, create an ElevenLabs Conversational AI agent and set{" "}
          <code className="rounded bg-ink-900 px-1 py-0.5 text-amber-glow">
            VITE_ELEVENLABS_AGENT_ID
          </code>{" "}
          in <code className="text-fog-300">frontend/.env</code>. The agent's
          tools (<span className="text-teal-glow">add_song_request</span>,{" "}
          <span className="text-teal-glow">add_tip</span>,{" "}
          <span className="text-teal-glow">add_shoutout</span>) post straight
          into the show. See{" "}
          <code className="text-fog-300">docs/07-hotline-setup.md</code>.
        </p>
      </div>
    );
  }

  const p = present(hotline.status);
  const onCall = hotline.live;
  const busy =
    hotline.status === "requesting-mic" || hotline.status === "connecting";

  const label = onCall
    ? "Hang up the hotline"
    : busy
      ? "Opening the line…"
      : "Call the hotline";

  return (
    <div className="panel-pad">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="label mb-0">Hotline</h3>
        {p.pill && (
          <span
            className={`flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] uppercase tracking-wider ${p.pillClass}`}
          >
            <span
              aria-hidden="true"
              className={`h-1.5 w-1.5 rounded-full ${
                onCall ? "bg-current animate-pulse-soft" : "bg-current"
              }`}
            />
            {p.pill}
          </span>
        )}
      </div>

      {/* The dial: a circular switchboard button that pulses when idle, ripples
          while dialling, and holds a steady halo once you're on the line. */}
      <div className="flex items-center gap-4">
        <button
          type="button"
          onClick={() => (onCall ? void hotline.stop() : void hotline.start())}
          disabled={busy}
          aria-label={label}
          title={label}
          className={`${DIAL_BASE} ${p.dialClass}`}
        >
          <span aria-hidden="true">{p.dialGlyph}</span>
        </button>

        <div className="min-w-0">
          <div className="text-sm font-medium text-fog-200">{label}</div>
          <p className="mt-0.5 text-xs leading-snug text-fog-400">
            {p.caption}
          </p>
        </div>
      </div>

      {/* What the operator captured this call — surfaced the instant a client
          tool fires, before the Tips/SongRequests panels catch up on their poll. */}
      {hotline.captures.length > 0 && (
        <ul className="mt-3 space-y-1.5 border-t border-ink-500/50 pt-3">
          {hotline.captures.map((c) => (
            <li
              key={c.id}
              className={`animate-capture flex items-start gap-2 text-xs ${
                c.state === "error" ? "text-signal-red" : "text-teal-glow"
              }`}
            >
              <span
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-teal-glow/70"
              >
                {c.state === "error" ? "⚠" : (CAPTURE_GLYPH[c.action] ?? "✓")}
              </span>
              <span className="leading-snug">{c.label}</span>
            </li>
          ))}
        </ul>
      )}

      {/* A line problem (denial / drop) — distinct from the per-capture errors. */}
      {hotline.error &&
        (hotline.status === "error" || hotline.status === "mic-denied") && (
          <p className="mt-2 text-xs text-signal-red">{hotline.error}</p>
        )}

      <p className="mt-3 text-[11px] italic text-fog-400">
        Whatever you leave surfaces inside the shows — usually within a few
        slots.
      </p>
    </div>
  );
}
