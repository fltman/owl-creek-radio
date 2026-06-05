import { useCallback, useMemo, useRef, useState } from "react";
import { useConversation } from "@elevenlabs/react";
import { api, AGENT_ID } from "../api/client";
import type { HotlineAction } from "../api/types";

// In-browser hotline: wraps @elevenlabs/react useConversation with client tools
// that post structured caller intent to /api/hotline/client-tool. The agent is
// configured (in the ElevenLabs dashboard) with tools named add_song_request,
// add_tip, add_shoutout and "Wait for response" enabled so the spoken
// confirmation we return is read back to the caller. See docs/07-hotline-setup.md.
//
// Gracefully disabled when VITE_ELEVENLABS_AGENT_ID is blank: `configured` is
// false and the UI shows "hotline not configured".
//
// NOTE: this hook must be used within a <ConversationProvider> (mounted in
// App.tsx) — that's the 1.x requirement of @elevenlabs/react.

// The full switchboard call lifecycle. The SDK only knows
// disconnected|connecting|connected|error, but the call *feels* like more than
// that, so we model the extra UX beats ourselves:
//   idle           — nothing dialled yet
//   requesting-mic — asking the browser for the microphone (pre-session)
//   mic-denied     — the caller refused (or has no) microphone
//   connecting     — mic granted, opening the WebRTC line
//   listening      — connected, the agent is waiting on the caller
//   speaking       — connected, the host (agent) is talking
//   ended          — the call hung up cleanly
//   error          — the line dropped / failed
export type HotlineStatus =
  | "idle"
  | "requesting-mic"
  | "mic-denied"
  | "connecting"
  | "listening"
  | "speaking"
  | "ended"
  | "error";

interface ClientToolParams {
  // ElevenLabs passes the agent's collected fields as a flat object. We forward
  // the whole payload to the backend, which knows how to map each action.
  [key: string]: unknown;
  conversation_id?: string;
}

// A single thing the agent captured during the call — surfaced in the UI as a
// small "got it" confirmation line so the caller sees their tip/request/shoutout
// land in real time (the Tips/SongRequests panels then promote it on their poll).
export interface HotlineCapture {
  id: number;
  action: HotlineAction;
  /** Friendly, on-air phrasing, e.g. "Got it — one for Laura, coming up." */
  label: string;
  /** "ok" while the backend write is in flight is treated as ok optimistically. */
  state: "ok" | "error";
}

export interface HotlineState {
  configured: boolean;
  status: HotlineStatus;
  /** True only while connected — distinguishes the live ring from idle. */
  live: boolean;
  isSpeaking: boolean;
  /** The things the agent captured this call (newest last). */
  captures: HotlineCapture[];
  /** The most recent capture, for a compact single-line surface. */
  lastCapture: HotlineCapture | null;
  error: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
}

// --- payload field extraction ------------------------------------------------
// The agent hands us a flat bag of collected fields. We only read it to phrase a
// warm confirmation; the backend remains the source of truth for the record.
function str(params: ClientToolParams, ...keys: string[]): string | null {
  for (const k of keys) {
    const v = params[k];
    if (typeof v === "string" && v.trim()) return v.trim();
  }
  return null;
}

// Build the on-air confirmation line. Prefer the backend's spoken_confirmation
// (it is what the caller actually hears), but fall back to a phrasing built from
// the captured fields so the UI still says something specific and human.
function captureLabel(
  action: HotlineAction,
  params: ClientToolParams,
  spoken: string | null,
): string {
  if (spoken && spoken.trim()) return spoken.trim();

  const caller = str(params, "caller_name", "caller", "name", "from");
  if (action === "add_song_request") {
    const song = str(params, "song_request", "title", "song", "track");
    if (song && caller) return `Got it — “${song}” for ${caller}, coming up.`;
    if (song) return `Got it — “${song}”, coming up.`;
    if (caller) return `Got it — a request for ${caller}, coming up.`;
    return "Got it — your request is in the stack.";
  }
  if (action === "add_tip") {
    const topic = str(params, "tip_topic", "topic", "subject");
    if (topic) return `Noted — a tip about ${topic}. Thanks for calling in.`;
    return "Noted — your tip is on the board. Thanks for calling in.";
  }
  // add_shoutout
  const to = str(params, "to", "recipient", "shoutout_to") ?? caller;
  if (to) return `Got it — a shoutout to ${to}, coming up.`;
  return "Got it — your shoutout is queued for the show.";
}

export function useHotline(): HotlineState {
  const configured = AGENT_ID.length > 0;
  const [status, setStatus] = useState<HotlineStatus>("idle");
  const [captures, setCaptures] = useState<HotlineCapture[]>([]);
  const [error, setError] = useState<string | null>(null);
  const captureSeq = useRef(0);

  const pushCapture = useCallback(
    (action: HotlineAction, label: string, state: "ok" | "error") => {
      captureSeq.current += 1;
      const id = captureSeq.current;
      setCaptures((prev) => [...prev, { id, action, label, state }]);
    },
    [],
  );

  // One generic handler factory per hotline action. Returns the backend's
  // spoken_confirmation string so the agent can read it back to the caller, and
  // optimistically surfaces a capture line in the UI the instant the tool fires.
  const makeTool = useCallback(
    (action: HotlineAction) =>
      async (params: ClientToolParams): Promise<string> => {
        const conversation_id =
          (typeof params.conversation_id === "string" &&
            params.conversation_id) ||
          "browser-session";
        try {
          const res = await api.hotlineClientTool({
            action,
            conversation_id,
            payload: params,
          });
          const label = captureLabel(
            action,
            params,
            res.spoken_confirmation ?? null,
          );
          pushCapture(action, label, "ok");
          return (
            res.spoken_confirmation ??
            "Thank you — I've made a note of that for the show."
          );
        } catch (e) {
          const msg = e instanceof Error ? e.message : "hotline write failed";
          setError(msg);
          pushCapture(
            action,
            "Sorry — that one didn't make it onto the board.",
            "error",
          );
          return "Sorry — something went wrong noting that down.";
        }
      },
    [pushCapture],
  );

  const clientTools = useMemo(
    () => ({
      add_song_request: makeTool("add_song_request"),
      add_tip: makeTool("add_tip"),
      add_shoutout: makeTool("add_shoutout"),
    }),
    [makeTool],
  );

  const conversation = useConversation({
    clientTools,
    onConnect: () => {
      // Land on "listening" — onModeChange will flip us to "speaking" the
      // moment the host opens their mouth.
      setStatus("listening");
      setError(null);
    },
    onModeChange: ({ mode }: { mode: "speaking" | "listening" }) => {
      // Only reflect mode while we're actually on a live call; ignore late
      // events after the line has dropped.
      setStatus((prev) =>
        prev === "listening" || prev === "speaking"
          ? mode === "speaking"
            ? "speaking"
            : "listening"
          : prev,
      );
    },
    onDisconnect: () => setStatus("ended"),
    onError: (message: unknown) => {
      setStatus("error");
      setError(typeof message === "string" ? message : "the line dropped");
    },
  });

  const start = useCallback(async () => {
    if (!configured) return;
    setCaptures([]);
    setError(null);
    // 1) Ask for the microphone first, from this user gesture. This is its own
    //    visible beat so we can show "allow the microphone" and tell a denial
    //    apart from a connection failure.
    setStatus("requesting-mic");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      const name = e instanceof DOMException ? e.name : "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        setStatus("mic-denied");
        setError(
          "Microphone blocked. Allow mic access in your browser, then call again.",
        );
      } else if (name === "NotFoundError" || name === "OverconstrainedError") {
        setStatus("mic-denied");
        setError("No microphone found. Plug one in, then call again.");
      } else {
        setStatus("error");
        setError(
          e instanceof Error ? e.message : "couldn't reach your microphone",
        );
      }
      return;
    }
    // The SDK opens its own capture track; release this probe stream so we don't
    // hold a second mic handle (and the OS "mic in use" light) open needlessly.
    stream.getTracks().forEach((t) => t.stop());

    // 2) Mic granted — open the WebRTC line.
    setStatus("connecting");
    try {
      await conversation.startSession({
        agentId: AGENT_ID,
        connectionType: "webrtc",
      });
    } catch (e) {
      setStatus("error");
      setError(
        e instanceof Error ? e.message : "could not start the hotline call",
      );
    }
  }, [configured, conversation]);

  const stop = useCallback(async () => {
    try {
      await conversation.endSession();
    } finally {
      setStatus("ended");
    }
  }, [conversation]);

  const live = status === "listening" || status === "speaking";

  return {
    configured,
    status,
    live,
    isSpeaking: conversation.isSpeaking,
    captures,
    lastCapture: captures.length ? captures[captures.length - 1] : null,
    error,
    start,
    stop,
  };
}
