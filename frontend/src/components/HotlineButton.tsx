import { useHotline } from "../hooks/useHotline";

// The hotline Call button: opens an in-browser WebRTC voice session with the
// ElevenLabs Conversational AI agent. Disabled (with a clear message) when no
// VITE_ELEVENLABS_AGENT_ID is configured.

const STATUS_TEXT: Record<string, string> = {
  idle: "Call the hotline",
  connecting: "Connecting…",
  connected: "On the line — hang up",
  ended: "Call the hotline",
  error: "Try the hotline again",
};

export function HotlineButton() {
  const hotline = useHotline();

  if (!hotline.configured) {
    return (
      <div className="panel-pad">
        <h3 className="label">Hotline</h3>
        <p className="text-sm text-fog-400">
          Hotline not configured. Set{" "}
          <code className="rounded bg-ink-900 px-1 py-0.5 text-amber-glow">
            VITE_ELEVENLABS_AGENT_ID
          </code>{" "}
          in <code className="text-fog-300">frontend/.env</code> once the
          ElevenLabs agent exists.
        </p>
      </div>
    );
  }

  const live = hotline.status === "connected";
  const connecting = hotline.status === "connecting";

  return (
    <div className="panel-pad">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="label mb-0">Hotline</h3>
        {live && (
          <span className="flex items-center gap-1.5 text-[11px] uppercase tracking-wider text-teal-glow">
            <span
              className={`h-2 w-2 rounded-full ${
                hotline.isSpeaking
                  ? "bg-amber-glow animate-pulse-soft"
                  : "bg-teal-glow"
              }`}
            />
            {hotline.isSpeaking ? "host speaking" : "listening"}
          </span>
        )}
      </div>

      <button
        type="button"
        onClick={() => (live ? void hotline.stop() : void hotline.start())}
        disabled={connecting}
        className={live ? "btn-danger w-full" : "btn-teal w-full"}
      >
        {STATUS_TEXT[hotline.status] ?? "Call the hotline"}
      </button>

      <p className="mt-2 text-xs text-fog-400">
        Leave a tip, request a song, or send a shoutout — it surfaces inside the
        shows.
      </p>

      {hotline.lastEvent && (
        <p className="mt-1 text-xs text-teal-glow">{hotline.lastEvent}</p>
      )}
      {hotline.error && (
        <p className="mt-1 text-xs text-signal-red">{hotline.error}</p>
      )}
    </div>
  );
}
