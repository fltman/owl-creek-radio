import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { RenderStatus } from "../api/types";

// Polls GET /api/render/status on an interval to drive the buffer meter and
// gap-risk warnings. Pauses polling when the tab is hidden.
export function useRenderStatus(intervalMs = 5000) {
  const [status, setStatus] = useState<RenderStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const fetchOnce = useCallback(async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      const s = await api.renderStatus(ctrl.signal);
      setStatus(s);
      setError(null);
    } catch (e) {
      if (ctrl.signal.aborted) return;
      setError(e instanceof Error ? e.message : "render status unavailable");
    }
  }, []);

  useEffect(() => {
    let timer: number | null = null;
    const tick = () => {
      if (document.visibilityState === "visible") void fetchOnce();
    };
    void fetchOnce();
    timer = window.setInterval(tick, intervalMs);
    const onVis = () => {
      if (document.visibilityState === "visible") void fetchOnce();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      if (timer !== null) window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
      abortRef.current?.abort();
    };
  }, [fetchOnce, intervalMs]);

  return { status, error, refresh: fetchOnce };
}
