import { useCallback, useMemo, useState } from "react";
import { useConversation } from "@elevenlabs/react";
import { api, AGENT_ID } from "../api/client";
import type { HotlineAction } from "../api/types";

// In-browser hotline: wraps @elevenlabs/react useConversation with client tools
// that post structured caller intent to /api/hotline/client-tool. The agent is
// configured (in the ElevenLabs dashboard) with tools named add_song_request,
// add_tip, add_shoutout and "Wait for response" enabled so the spoken
// confirmation we return is read back to the caller.
//
// Gracefully disabled when VITE_ELEVENLABS_AGENT_ID is blank: `configured` is
// false and the UI shows "hotline not configured".
//
// NOTE: this hook must be used within a <ConversationProvider> (mounted in
// App.tsx) — that's the 1.x requirement of @elevenlabs/react.

export type HotlineStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "ended"
  | "error";

interface ClientToolParams {
  // ElevenLabs passes the agent's collected fields as a flat object. We forward
  // the whole payload to the backend, which knows how to map each action.
  [key: string]: unknown;
  conversation_id?: string;
}

export interface HotlineState {
  configured: boolean;
  status: HotlineStatus;
  isSpeaking: boolean;
  lastEvent: string | null;
  error: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
}

export function useHotline(): HotlineState {
  const configured = AGENT_ID.length > 0;
  const [status, setStatus] = useState<HotlineStatus>("idle");
  const [lastEvent, setLastEvent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // One generic handler factory per hotline action. Returns the backend's
  // spoken_confirmation string so the agent can read it back to the caller.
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
          const label =
            action === "add_song_request"
              ? "Song request logged."
              : action === "add_tip"
                ? "Tip logged."
                : "Shoutout logged.";
          setLastEvent(label);
          return (
            res.spoken_confirmation ??
            "Thank you — I've made a note of that for the show."
          );
        } catch (e) {
          const msg = e instanceof Error ? e.message : "hotline write failed";
          setError(msg);
          return "Sorry — something went wrong noting that down.";
        }
      },
    [],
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
      setStatus("connected");
      setError(null);
    },
    onDisconnect: () => setStatus("ended"),
    onError: (message: unknown) => {
      setStatus("error");
      setError(typeof message === "string" ? message : "hotline error");
    },
  });

  const start = useCallback(async () => {
    if (!configured) return;
    setStatus("connecting");
    setError(null);
    try {
      // Mic permission must be granted from a user gesture (the Call button).
      await navigator.mediaDevices.getUserMedia({ audio: true });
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

  return {
    configured,
    status,
    isSpeaking: conversation.isSpeaking,
    lastEvent,
    error,
    start,
    stop,
  };
}
