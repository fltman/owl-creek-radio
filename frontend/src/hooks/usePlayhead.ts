import { useCallback, useEffect, useRef, useState } from "react";
import { api, mediaUrl } from "../api/client";
import type { NowPlaying } from "../api/types";

// Drives a single <audio> element as a queue-draining radio playhead.
//
// Lifecycle (per docs/02 contract decision #2):
//   1. on mount: GET /player/now-playing (resume mid-slot); if 204, GET /next.
//   2. play current.audio_path in one <audio>; persist position every ~3s via
//      POST /player/progress (returns should_prefetch).
//   3. on 'ended': GET /player/next?finished_slot_id=<current> which atomically
//      airs the finished slot, fires the memory hook, returns the next ready one.
//   4. is_fallback (id:-1): the 3-rung gap ladder (PLAN §3.5) —
//      - "bed": loop the ambient bed in-element, keep polling /next (no finished
//        id, so no real slot is consumed) until a real ready slot appears.
//      - "evergreen": a SHORT finite community bulletin — play it through ONCE
//        (do NOT loop), then on 'ended' call /next again (no finished id) which
//        returns the next ready real slot, another evergreen, or the bed.
//        Still is_fallback, so it never marks a real slot aired.
//
// The hook owns the <audio> ref; the Player component renders <audio ref={...}>.

const PROGRESS_INTERVAL_MS = 3000;
const FALLBACK_POLL_MS = 4000;
const VOLUME_KEY = "kowl.volume";

// A fallback that should loop in-element and be polled past (the ambient bed),
// vs. an evergreen which is a finite item played through once like a real slot.
// Absent fallback_kind on a fallback payload → treat as the looping bed.
function isLoopingBed(np: NowPlaying): boolean {
  return np.is_fallback && np.fallback_kind !== "evergreen";
}

function loadVolume(): number {
  if (typeof window === "undefined") return 1;
  const raw = window.localStorage.getItem(VOLUME_KEY);
  const v = raw === null ? NaN : Number(raw);
  return Number.isFinite(v) ? Math.min(1, Math.max(0, v)) : 1;
}

export interface PlayheadState {
  current: NowPlaying | null;
  playing: boolean;
  offsetSec: number;
  durationSec: number;
  readyAheadSeconds: number | null;
  volume: number;
  /** Slot id we've warmed in the prefetch element, if any (for UI/debug). */
  prefetchedSlotId: number | null;
  loading: boolean;
  error: string | null;
}

export interface PlayheadControls extends PlayheadState {
  audioRef: React.RefObject<HTMLAudioElement>;
  /** Hidden secondary element used only to warm the next slot's audio. */
  prefetchRef: React.RefObject<HTMLAudioElement>;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  skip: () => void;
  reload: () => void;
  setVolume: (v: number) => void;
}

export function usePlayhead(): PlayheadControls {
  const audioRef = useRef<HTMLAudioElement>(null);
  const prefetchRef = useRef<HTMLAudioElement>(null);

  const [current, setCurrent] = useState<NowPlaying | null>(null);
  const [playing, setPlaying] = useState(false);
  const [offsetSec, setOffsetSec] = useState(0);
  const [durationSec, setDurationSec] = useState(0);
  const [readyAheadSeconds, setReadyAhead] = useState<number | null>(null);
  const [volume, setVolumeState] = useState<number>(loadVolume);
  const volumeRef = useRef<number>(volume);
  const [prefetchedSlotId, setPrefetchedSlotId] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Refs that callbacks read without re-subscribing.
  const currentRef = useRef<NowPlaying | null>(null);
  const playingRef = useRef(false);
  const fallbackTimer = useRef<number | null>(null);
  const transitioning = useRef(false);
  // User intent to play — set ONLY by play()/pause(), never by the natural-end
  // 'pause'/'ended'/load events. advance() reads this so a slot that ends while
  // playing flows into the next one (playingRef races with those end events and
  // would otherwise load the next slot paused).
  const wantsToPlay = useRef(false);
  // Warmed-but-not-yet-played next slot: { slot_id, src }.
  const prefetched = useRef<{ slotId: number; src: string } | null>(null);

  const setCurrentBoth = useCallback((np: NowPlaying | null) => {
    currentRef.current = np;
    setCurrent(np);
  }, []);

  // Load a slot's audio into the element and (optionally) start playback.
  const loadSlot = useCallback(
    (np: NowPlaying, autoplay: boolean, seekTo = 0) => {
      setCurrentBoth(np);
      setError(null);
      const el = audioRef.current;
      if (!el) return;
      const src = mediaUrl(np.audio_path);
      // Loop ONLY the ambient bed in-element. An evergreen bulletin is finite —
      // it plays through once and its 'ended' advances the ladder via /next.
      el.loop = isLoopingBed(np);
      el.volume = volumeRef.current;
      // If we warmed this exact slot in the prefetch element, the browser HTTP
      // cache + decoded buffer make the swap effectively gapless.
      if (prefetched.current && prefetched.current.slotId === np.slot_id) {
        prefetched.current = null;
        setPrefetchedSlotId(null);
        const pf = prefetchRef.current;
        if (pf) {
          pf.removeAttribute("src");
          pf.load();
        }
      }
      if (el.src !== src) {
        el.src = src;
      }
      el.load();
      const startAt = () => {
        if (seekTo > 0 && Number.isFinite(el.duration)) {
          try {
            el.currentTime = seekTo;
          } catch {
            /* ignore seek errors before metadata */
          }
        }
        if (autoplay) {
          void el.play().catch(() => {
            // Autoplay can be blocked until a user gesture; stay paused.
            setPlaying(false);
            playingRef.current = false;
          });
        }
      };
      if (seekTo > 0) {
        el.addEventListener("loadedmetadata", startAt, { once: true });
      } else {
        startAt();
      }
    },
    [setCurrentBoth],
  );

  const clearFallbackTimer = useCallback(() => {
    if (fallbackTimer.current !== null) {
      window.clearTimeout(fallbackTimer.current);
      fallbackTimer.current = null;
    }
  }, []);

  // Warm the next READY slot's audio in a hidden secondary element so the
  // boundary swap is gapless. We must not call /player/next (it would consume a
  // slot), so we peek the coming-up rail, take the first 'ready' item, fetch its
  // audio_path, and preload it. The browser HTTP cache makes the later real swap
  // instant. Idempotent: skips if the same slot is already warmed.
  const prefetchNext = useCallback(async () => {
    const pf = prefetchRef.current;
    if (!pf) return;
    try {
      const upcoming = await api.comingUp(6);
      const cur = currentRef.current;
      const nextReady = upcoming.find(
        (it) =>
          it.status === "ready" &&
          it.slot_id >= 0 &&
          (!cur || it.slot_id !== cur.slot_id),
      );
      if (!nextReady) return;
      if (prefetched.current?.slotId === nextReady.slot_id) return; // already warm
      const slot = await api.getSlot(nextReady.slot_id);
      if (!slot.audio_path) return;
      const src = mediaUrl(slot.audio_path);
      pf.preload = "auto";
      pf.src = src;
      pf.load();
      prefetched.current = { slotId: nextReady.slot_id, src };
      setPrefetchedSlotId(nextReady.slot_id);
    } catch {
      /* best-effort warm-up; the real swap still works without it */
    }
  }, []);

  // Poll /next without a finished id (so no real slot is consumed) while the
  // ambient bed loops in the element. We switch the instant /next returns
  // anything that isn't the looping bed — a real ready slot, OR an evergreen
  // bulletin (finite; its own 'ended' will re-poll). Only keep looping + polling
  // while the bed is still the only thing on offer.
  const pollForRealSlot = useCallback(() => {
    clearFallbackTimer();
    fallbackTimer.current = window.setTimeout(async () => {
      try {
        const np = await api.next();
        if (!isLoopingBed(np)) {
          loadSlot(np, wantsToPlay.current);
          clearFallbackTimer();
          return;
        }
      } catch {
        /* keep looping the bed; try again */
      }
      pollForRealSlot();
    }, FALLBACK_POLL_MS);
  }, [clearFallbackTimer, loadSlot]);

  // Advance to the next slot after the current one ends.
  const advance = useCallback(
    async (finishedSlotId?: number) => {
      if (transitioning.current) return;
      transitioning.current = true;
      try {
        const np = await api.next(finishedSlotId);
        loadSlot(np, wantsToPlay.current);
        // Only the looping ambient bed needs the poll-for-real-slot watchdog.
        // A real slot and a finite evergreen both end naturally and re-advance
        // (the evergreen with no finished id, so it airs no real slot).
        if (isLoopingBed(np)) {
          pollForRealSlot();
        } else {
          clearFallbackTimer();
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to load next slot");
      } finally {
        transitioning.current = false;
      }
    },
    [loadSlot, pollForRealSlot, clearFallbackTimer],
  );

  // Initial load: resume now-playing, else drain the queue.
  const bootstrap = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const np = await api.nowPlaying();
      if (np) {
        loadSlot(np, false, np.offset_sec ?? 0);
      } else {
        const next = await api.next();
        loadSlot(next, false);
        // Watchdog only for the looping bed; an evergreen ends on its own.
        if (isLoopingBed(next)) pollForRealSlot();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start playout");
    } finally {
      setLoading(false);
    }
  }, [loadSlot, pollForRealSlot]);

  useEffect(() => {
    void bootstrap();
    return () => clearFallbackTimer();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Progress heartbeat: persist position ~every 3s while we have a real slot and
  // are actually playing. Pause halts the heartbeat (per the contract); resume
  // picks it up again. While the fallback bed is bridging a gap we don't beat the
  // real playhead — pollForRealSlot is what keeps watch there.
  useEffect(() => {
    const id = window.setInterval(async () => {
      const np = currentRef.current;
      const el = audioRef.current;
      if (!np || !el || np.is_fallback || np.slot_id < 0) return;
      if (!playingRef.current) return; // paused → heartbeat halted
      try {
        const res = await api.progress({
          slot_id: np.slot_id,
          offset_sec: Number.isFinite(el.currentTime) ? el.currentTime : 0,
          playing: true,
        });
        setReadyAhead(res.ready_ahead_seconds);
        if (res.should_prefetch) {
          // Near the boundary: warm the next ready slot's audio so the swap is
          // gapless, and nudge the worker to top up the buffer behind it.
          void prefetchNext();
          void api.renderTick().catch(() => undefined);
        }
      } catch {
        /* transient; next tick retries */
      }
    }, PROGRESS_INTERVAL_MS);
    return () => window.clearInterval(id);
  }, [prefetchNext]);

  // Apply volume changes live to whichever element is sounding.
  useEffect(() => {
    volumeRef.current = volume;
    if (audioRef.current) audioRef.current.volume = volume;
    if (typeof window !== "undefined") {
      window.localStorage.setItem(VOLUME_KEY, String(volume));
    }
  }, [volume]);

  // Wire audio element events.
  useEffect(() => {
    const el = audioRef.current;
    if (!el) return;

    const onTime = () => setOffsetSec(el.currentTime);
    const onDuration = () =>
      setDurationSec(Number.isFinite(el.duration) ? el.duration : 0);
    const onPlay = () => {
      playingRef.current = true;
      setPlaying(true);
    };
    const onPause = () => {
      playingRef.current = false;
      setPlaying(false);
    };
    const onEnded = () => {
      const np = currentRef.current;
      // A real slot ends → advance with its id (airs it). An evergreen is finite
      // and also fires 'ended' → advance with NO id (re-polls the ladder, airs
      // no real slot). The looping bed never fires 'ended'.
      if (np && !np.is_fallback && np.slot_id >= 0) {
        void advance(np.slot_id);
      } else {
        void advance();
      }
    };
    const onError = () => {
      const np = currentRef.current;
      // A bad/missing slot audio shouldn't gap the stream — skip forward. A real
      // slot re-airs+advances; a broken evergreen re-polls the ladder for the
      // next item. (The looping bed errors are left alone — pollForRealSlot is
      // already watching and a transient bed error mustn't drop us off it.)
      if (np && !np.is_fallback && np.slot_id >= 0) {
        void advance(np.slot_id);
      } else if (np && np.fallback_kind === "evergreen") {
        void advance();
      }
    };

    el.addEventListener("timeupdate", onTime);
    el.addEventListener("durationchange", onDuration);
    el.addEventListener("loadedmetadata", onDuration);
    el.addEventListener("play", onPlay);
    el.addEventListener("pause", onPause);
    el.addEventListener("ended", onEnded);
    el.addEventListener("error", onError);
    return () => {
      el.removeEventListener("timeupdate", onTime);
      el.removeEventListener("durationchange", onDuration);
      el.removeEventListener("loadedmetadata", onDuration);
      el.removeEventListener("play", onPlay);
      el.removeEventListener("pause", onPause);
      el.removeEventListener("ended", onEnded);
      el.removeEventListener("error", onError);
    };
  }, [advance]);

  const play = useCallback(() => {
    const el = audioRef.current;
    if (!el) return;
    wantsToPlay.current = true;
    void el.play().catch((e) => {
      setError(e instanceof Error ? e.message : "Playback blocked");
    });
  }, []);

  const pause = useCallback(() => {
    wantsToPlay.current = false;
    audioRef.current?.pause();
  }, []);

  const toggle = useCallback(() => {
    if (playingRef.current) pause();
    else play();
  }, [play, pause]);

  const skip = useCallback(() => {
    const np = currentRef.current;
    if (np && !np.is_fallback && np.slot_id >= 0) {
      void advance(np.slot_id);
    } else {
      void advance();
    }
  }, [advance]);

  const reload = useCallback(() => {
    void bootstrap();
  }, [bootstrap]);

  const setVolume = useCallback((v: number) => {
    const clamped = Math.min(1, Math.max(0, v));
    setVolumeState(clamped);
  }, []);

  return {
    audioRef,
    prefetchRef,
    current,
    playing,
    offsetSec,
    durationSec,
    readyAheadSeconds,
    volume,
    prefetchedSlotId,
    loading,
    error,
    play,
    pause,
    toggle,
    skip,
    reload,
    setVolume,
  };
}
