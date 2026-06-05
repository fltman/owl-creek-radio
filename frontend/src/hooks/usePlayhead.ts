import { useCallback, useEffect, useRef, useState } from "react";
import { api, mediaUrl } from "../api/client";
import type { HistoryItem, NowPlaying } from "../api/types";

// Drives the radio playhead with a TWO-DECK (A/B) model so slot boundaries can
// CROSSFADE instead of hard-cutting.
//
// Two <audio> elements act as decks. One is "active" (sounding); the other is
// the "idle" deck, used both to warm (prefetch) the next ready slot's audio and
// to fade IN under the outgoing slot at the boundary. Near the end of a real,
// playing slot — when the next ready slot is already warmed in the idle deck —
// we start the idle deck, equal-power ramp the two volumes over ~CROSSFADE_MS,
// then promote the idle deck to active. This gives a real radio segue (the next
// bed comes up under the closing words) instead of an abrupt cut.
//
// Everything else is the careful single-deck behavior, now targeting whichever
// deck is active. The crossfade is a PURE ENHANCEMENT on the happy path; any
// time it can't apply (no warmed next, autoplay blocked, the fallback bed, an
// evergreen bulletin, an unknown duration) we fall back to the hard swap, so the
// never-gap ladder is untouched.
//
// Lifecycle (per docs/02 contract decision #2):
//   1. on mount: GET /player/now-playing (resume mid-slot); if 204, GET /next.
//   2. play current.audio_path in the active deck; persist position every ~3s
//      via POST /player/progress (returns should_prefetch).
//   3. near the boundary: warm the next ready slot in the idle deck, then either
//      CROSSFADE into it, or — on 'ended' if no fade happened — hard-advance via
//      GET /player/next?finished_slot_id=<current> (airs the finished slot, fires
//      the memory hook, returns the next ready one).
//   4. is_fallback (id:-1): the 3-rung gap ladder (PLAN §3.5) —
//      - "bed": loop the ambient bed in-element, keep polling /next (no finished
//        id, so no real slot is consumed) until a real ready slot appears.
//      - "evergreen": a SHORT finite community bulletin — play it through ONCE
//        (do NOT loop), then on 'ended' call /next again (no finished id) which
//        returns the next ready real slot, another evergreen, or the bed.
//        Still is_fallback, so it never marks a real slot aired.

const PROGRESS_INTERVAL_MS = 3000;
const FALLBACK_POLL_MS = 4000;
const VOLUME_KEY = "kowl.volume";
// Crossfade length at the seam between two real slots. Long enough to feel like
// a radio segue (the next bed swells under the closing words), short enough not
// to swallow much of either slot. Spacing rules guarantee a song or ident sits
// between any two spoken segments, so a fade never muddies two voices together.
const CROSSFADE_MS = 550;
// While the listener is on the hotline, the broadcast ducks down under the call
// (like turning your radio down to take a call) and fades back when it ends.
const DUCK_FACTOR = 0.14;
const DUCK_RAMP_MS = 380;
const CROSSFADE_SEC = CROSSFADE_MS / 1000;

// A fallback that should loop in-element and be polled past (the ambient bed),
// vs. an evergreen which is a finite item played through once like a real slot.
// Absent fallback_kind on a fallback payload → treat as the looping bed.
function isLoopingBed(np: NowPlaying): boolean {
  return np.is_fallback && np.fallback_kind !== "evergreen";
}

function isRealSlot(np: NowPlaying | null): boolean {
  return !!np && !np.is_fallback && np.slot_id >= 0;
}

function clampVol(v: number): number {
  return Math.min(1, Math.max(0, v));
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
  /** Slot id we've warmed in the idle deck, if any (for UI/debug). */
  prefetchedSlotId: number | null;
  /** True while a boundary crossfade is in flight (for UI/debug). */
  crossfading: boolean;
  /** True while the broadcast is ducked under a hotline call. */
  ducked: boolean;
  /** "live" (the broadcast) or "rewind" (replaying an aired segment). */
  mode: "live" | "rewind";
  /** Recently-aired segments (newest first) for the "earlier tonight" rail. */
  history: HistoryItem[];
  /** Index into `history` of the segment being replayed, or null in live. */
  rewindIndex: number | null;
  loading: boolean;
  error: string | null;
}

export interface PlayheadControls extends PlayheadState {
  /** Deck A — one of the two alternating <audio> elements. */
  deckARef: React.RefObject<HTMLAudioElement>;
  /** Deck B — the other alternating <audio> element. */
  deckBRef: React.RefObject<HTMLAudioElement>;
  /** Deck R — the dedicated rewind/replay <audio> element. */
  rewindElRef: React.RefObject<HTMLAudioElement>;
  play: () => void;
  pause: () => void;
  toggle: () => void;
  skip: () => void;
  reload: () => void;
  setVolume: (v: number) => void;
  /** Duck the broadcast down under a hotline call (and back up on hang-up). */
  setDucked: (on: boolean) => void;
  /** The live audio analyser for the visualizer, or null before the first play. */
  getAnalyser: () => AnalyserNode | null;
  /** The rewind-deck analyser (deck R), or null. */
  getRewindAnalyser: () => AnalyserNode | null;
  /** (Re)fetch the recently-aired history feed. */
  loadHistory: () => Promise<void>;
  /** Replay a specific aired segment (by slot id) — enters rewind mode. */
  enterHistory: (slotId: number) => void;
  /** ⏮ step to an older aired segment (enters rewind from live). */
  rewindPrev: () => void;
  /** ⏭ step toward live; past the newest rejoins live. */
  rewindNext: () => void;
  /** Rejoin the live edge. */
  returnToLive: () => void;
}

export function usePlayhead(): PlayheadControls {
  const deckARef = useRef<HTMLAudioElement>(null);
  const deckBRef = useRef<HTMLAudioElement>(null);
  // Which deck (0=A, 1=B) is currently sounding. The other is the idle deck used
  // to warm + fade in the next slot.
  const activeIdx = useRef<0 | 1>(0);

  const [current, setCurrent] = useState<NowPlaying | null>(null);
  const [playing, setPlaying] = useState(false);
  const [offsetSec, setOffsetSec] = useState(0);
  const [durationSec, setDurationSec] = useState(0);
  const [readyAheadSeconds, setReadyAhead] = useState<number | null>(null);
  const [volume, setVolumeState] = useState<number>(loadVolume);
  const volumeRef = useRef<number>(volume);
  // Duck multiplier (1 = full, DUCK_FACTOR = ducked under a hotline call). Kept
  // separate from the user's chosen volume so ducking never clobbers it.
  const [ducked, setDuckedState] = useState(false);
  const duckRef = useRef(1);
  const [prefetchedSlotId, setPrefetchedSlotId] = useState<number | null>(null);
  const [crossfading, setCrossfading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Refs that callbacks read without re-subscribing.
  const currentRef = useRef<NowPlaying | null>(null);
  const playingRef = useRef(false);
  const fallbackTimer = useRef<number | null>(null);
  const transitioning = useRef(false);
  // User intent to play — set ONLY by play()/pause(), never by the natural-end
  // 'pause'/'ended'/load events. The advance/crossfade paths read this so a slot
  // that ends while playing flows into the next one (playingRef races with those
  // end events and would otherwise load the next slot paused).
  const wantsToPlay = useRef(false);
  // Warmed-but-not-yet-played next slot in the idle deck: { slotId, src }.
  const prefetched = useRef<{ slotId: number; src: string } | null>(null);
  // Web Audio analysis graph for the live visualizer. Lazily built on the first
  // play() (a user gesture) so the AudioContext is allowed to run; both decks are
  // tapped so the spectrum follows the crossfade. Null until then → the
  // visualizer falls back to its animated mode.
  const audioCtxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const tappedRef = useRef<WeakSet<HTMLMediaElement>>(new WeakSet());

  // --- Rewind / "earlier tonight": a DEDICATED third deck (deck R) that replays
  // aired segments. The live A/B machine is never touched while in rewind; every
  // live mutator is gated on `modeRef.current === "live"`. Return-to-live re-uses
  // bootstrap() to re-derive the live edge. Deck R has its OWN analyser graph
  // (the live graph taps only A/B — createMediaElementSource is once-per-element).
  const rewindElRef = useRef<HTMLAudioElement>(null);
  const [mode, setMode] = useState<"live" | "rewind">("live");
  const modeRef = useRef<"live" | "rewind">("live");
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const historyRef = useRef<HistoryItem[]>([]);
  const [rewindIndex, setRewindIndex] = useState<number | null>(null);
  const rewindIndexRef = useRef<number | null>(null);
  const liveSnapshotRef = useRef<{ wasPlaying: boolean } | null>(null);
  const rewindBusyRef = useRef(false);
  const rewindCtxRef = useRef<AudioContext | null>(null);
  const rewindAnalyserRef = useRef<AnalyserNode | null>(null);
  const rewindTappedRef = useRef(false);

  const activeEl = useCallback(
    () => (activeIdx.current === 0 ? deckARef.current : deckBRef.current),
    [],
  );
  const idleEl = useCallback(
    () => (activeIdx.current === 0 ? deckBRef.current : deckARef.current),
    [],
  );

  const setCurrentBoth = useCallback((np: NowPlaying | null) => {
    currentRef.current = np;
    setCurrent(np);
  }, []);

  // The element actually making sound: deck R while rewinding, else the live
  // active deck. Volume + ducking target this.
  const soundingEl = useCallback(
    () => (modeRef.current === "rewind" ? rewindElRef.current : activeEl()),
    [activeEl],
  );

  // The volume actually applied to a deck = user volume × duck multiplier.
  const appliedVolume = useCallback(() => clampVol(volumeRef.current * duckRef.current), []);

  // Build (once) the Web Audio graph that feeds the live visualizer. Each deck's
  // audio is routed source → master gain → destination (so it still plays, and
  // element.volume / the crossfade still apply) AND source → analyser (a parallel
  // read-only tap). MUST be called from a user gesture so the context can run;
  // we resume it right after so a tapped element never sits in a suspended graph
  // (which would silence playback). Any failure leaves analyserRef null → the
  // visualizer keeps its animated fallback, and we never reroute a deck.
  const ensureAudioGraph = useCallback(() => {
    if (analyserRef.current) return; // already built
    const Ctx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!Ctx) return;
    // SAFETY: never tap cross-origin media. Routing a tainted (cross-origin)
    // element through Web Audio outputs SILENCE. When the media isn't same-origin
    // we skip the whole graph — audio keeps its native output (sound preserved)
    // and the visualizer animates instead of going live.
    const probe = activeEl();
    const probeUrl = probe?.currentSrc || probe?.src || "";
    if (probeUrl && !probeUrl.startsWith(window.location.origin)) return;
    try {
      const ctx = audioCtxRef.current ?? new Ctx();
      audioCtxRef.current = ctx;
      void ctx.resume(); // within the gesture → context runs before we tap
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256; // 128 frequency bins
      analyser.smoothingTimeConstant = 0.82;
      const master = ctx.createGain();
      master.connect(ctx.destination);
      for (const ref of [deckARef, deckBRef]) {
        const el = ref.current;
        if (!el || tappedRef.current.has(el)) continue;
        const src = ctx.createMediaElementSource(el);
        src.connect(master); // audio path → speakers
        src.connect(analyser); // analysis tap (no onward connection)
        tappedRef.current.add(el);
      }
      analyserRef.current = analyser;
    } catch {
      // Couldn't build the graph (e.g. an element already tapped) — leave the
      // analyser null so the visualizer animates instead. Playback is untouched.
      analyserRef.current = null;
    }
  }, [activeEl]);

  // The live analyser for the visualizer, or null when the graph isn't up yet
  // (before the first play) — the visualizer animates in that case.
  const getAnalyser = useCallback(() => analyserRef.current, []);

  // Deck R's OWN one-element analyser graph (kept separate from the live A/B
  // graph — deck R is never passed to ensureAudioGraph, preserving the
  // once-per-element createMediaElementSource invariant). Built lazily on the
  // first rewind play. Same same-origin guard; on failure the viz animates.
  const ensureRewindGraph = useCallback(() => {
    if (rewindAnalyserRef.current) return;
    const Ctx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!Ctx) return;
    const el = rewindElRef.current;
    if (!el) return;
    const url = el.currentSrc || el.src || "";
    if (url && !url.startsWith(window.location.origin)) return; // never tap cross-origin
    try {
      const ctx = rewindCtxRef.current ?? new Ctx();
      rewindCtxRef.current = ctx;
      void ctx.resume();
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.82;
      if (!rewindTappedRef.current) {
        const src = ctx.createMediaElementSource(el);
        const master = ctx.createGain();
        master.connect(ctx.destination);
        src.connect(master);
        src.connect(analyser);
        rewindTappedRef.current = true;
      }
      rewindAnalyserRef.current = analyser;
    } catch {
      rewindAnalyserRef.current = null;
    }
  }, []);

  const getRewindAnalyser = useCallback(() => rewindAnalyserRef.current, []);

  // Load a slot's audio into the ACTIVE deck and (optionally) start playback.
  // This is the hard-swap path (bootstrap, skip, 'ended' fallback, fallback bed).
  const loadSlot = useCallback(
    (np: NowPlaying, autoplay: boolean, seekTo = 0) => {
      setCurrentBoth(np);
      setError(null);
      const el = activeEl();
      if (!el) return;
      const src = mediaUrl(np.audio_path);
      // Loop ONLY the ambient bed in-element. An evergreen bulletin is finite —
      // it plays through once and its 'ended' advances the ladder via /next.
      el.loop = isLoopingBed(np);
      el.muted = false;
      el.volume = appliedVolume();
      // If we warmed this exact slot in the idle deck, the browser HTTP cache +
      // decoded buffer make even a hard swap effectively gapless.
      if (prefetched.current && prefetched.current.slotId === np.slot_id) {
        prefetched.current = null;
        setPrefetchedSlotId(null);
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
    [activeEl, setCurrentBoth],
  );

  const clearFallbackTimer = useCallback(() => {
    if (fallbackTimer.current !== null) {
      window.clearTimeout(fallbackTimer.current);
      fallbackTimer.current = null;
    }
  }, []);

  // Warm the next READY slot's audio in the IDLE deck so the boundary can
  // crossfade (or, failing that, hard-swap gaplessly). We must not call
  // /player/next (it would consume a slot), so we peek the coming-up rail, take
  // the first 'ready' item, fetch its audio_path, and preload it into the idle
  // deck. Idempotent: skips if the same slot is already warmed.
  const prefetchNext = useCallback(async () => {
    if (transitioning.current) return;
    const pf = idleEl();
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
      pf.loop = false;
      pf.muted = false;
      pf.preload = "auto";
      if (pf.src !== src) pf.src = src;
      pf.load();
      prefetched.current = { slotId: nextReady.slot_id, src };
      setPrefetchedSlotId(nextReady.slot_id);
    } catch {
      /* best-effort warm-up; the boundary still works without it */
    }
  }, [idleEl]);

  // Equal-power volume crossfade between the outgoing and incoming decks, then
  // run `done`. cos/sin keeps perceived loudness roughly constant across the seam.
  const rampCrossfade = useCallback(
    (outEl: HTMLAudioElement | null, inEl: HTMLAudioElement | null, target: number, done: () => void) => {
      const start = performance.now();
      const step = (now: number) => {
        const p = Math.min(1, (now - start) / CROSSFADE_MS);
        const eqOut = Math.cos((p * Math.PI) / 2); // 1 → 0
        const eqIn = Math.sin((p * Math.PI) / 2); // 0 → 1
        if (outEl) outEl.volume = clampVol(target * eqOut);
        if (inEl) inEl.volume = clampVol(target * eqIn);
        if (p < 1) {
          requestAnimationFrame(step);
        } else {
          if (inEl) inEl.volume = clampVol(target);
          done();
        }
      };
      requestAnimationFrame(step);
    },
    [],
  );

  // Poll /next without a finished id (so no real slot is consumed) while the
  // ambient bed loops in the active deck. We switch the instant /next returns
  // anything that isn't the looping bed — a real ready slot, OR an evergreen
  // bulletin (finite; its own 'ended' will re-poll).
  const pollForRealSlot = useCallback(() => {
    clearFallbackTimer();
    fallbackTimer.current = window.setTimeout(async () => {
      try {
        const np = await api.next();
        if (!isLoopingBed(np)) {
          loadSlot(np, wantsToPlay.current);
          clearFallbackTimer();
          if (isRealSlot(np)) void prefetchNext();
          return;
        }
      } catch {
        /* keep looping the bed; try again */
      }
      pollForRealSlot();
    }, FALLBACK_POLL_MS);
  }, [clearFallbackTimer, loadSlot, prefetchNext]);

  // Hard advance to the next slot (skip, 'ended' fallback, errors). Loads into
  // the active deck — no overlap. This is the safe path that drives the gap
  // ladder; the crossfade (below) is layered on top of it for the happy case.
  const advanceHard = useCallback(
    async (finishedSlotId?: number) => {
      if (transitioning.current) return;
      transitioning.current = true;
      try {
        const np = await api.next(finishedSlotId);
        loadSlot(np, wantsToPlay.current);
        if (isLoopingBed(np)) {
          pollForRealSlot();
        } else {
          clearFallbackTimer();
          if (isRealSlot(np)) void prefetchNext();
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "Failed to load next slot");
      } finally {
        transitioning.current = false;
      }
    },
    [loadSlot, pollForRealSlot, clearFallbackTimer, prefetchNext],
  );

  // Near-end boundary handler: airs the finished slot, then either CROSSFADES
  // into the warmed idle deck (happy path) or falls back to a hard swap. Called
  // from the active deck's timeupdate when the next slot is warmed, and never
  // while another transition is in flight.
  const startBoundary = useCallback(async () => {
    if (modeRef.current !== "live") return; // no live crossfade while rewinding
    if (transitioning.current) return;
    const cur = currentRef.current;
    if (!cur || !isRealSlot(cur)) return; // only segue out of a real, finite slot
    transitioning.current = true;

    let np: NowPlaying;
    try {
      np = await api.next(cur.slot_id); // airs the finished slot, returns next
    } catch {
      transitioning.current = false; // 'ended' will hard-advance as a fallback
      return;
    }

    const warmed = prefetched.current;
    const inEl = idleEl();
    // Overlap only when the idle deck is warmed with exactly the slot /next
    // returned — keyed on slot id (el.src is an absolute URL, not comparable to
    // our relative warmed.src).
    const canOverlap =
      isRealSlot(np) &&
      wantsToPlay.current &&
      !!warmed &&
      warmed.slotId === np.slot_id &&
      !!inEl;

    if (!canOverlap || !inEl) {
      // Hard swap on the active deck (covers fallback bed / evergreen / cold next).
      loadSlot(np, wantsToPlay.current);
      if (isLoopingBed(np)) pollForRealSlot();
      else {
        clearFallbackTimer();
        if (isRealSlot(np)) void prefetchNext();
      }
      transitioning.current = false;
      return;
    }

    // --- overlapping crossfade -------------------------------------------------
    const outEl = activeEl();
    inEl.loop = false;
    inEl.muted = false;
    try {
      inEl.currentTime = 0;
    } catch {
      /* ignore pre-metadata seek */
    }
    inEl.volume = 0;
    try {
      await inEl.play();
    } catch {
      // Autoplay of the idle deck blocked — fall back to a hard swap.
      loadSlot(np, wantsToPlay.current);
      transitioning.current = false;
      return;
    }

    // Promote the idle deck to active; the UI now reflects the incoming slot.
    activeIdx.current = (activeIdx.current === 0 ? 1 : 0) as 0 | 1;
    prefetched.current = null;
    setPrefetchedSlotId(null);
    setCurrentBoth(np);
    setCrossfading(true);

    rampCrossfade(outEl, inEl, appliedVolume(), () => {
      if (outEl) {
        outEl.pause();
        outEl.loop = false;
        outEl.volume = appliedVolume(); // reset for its next life as idle deck
      }
      setCrossfading(false);
      transitioning.current = false;
      void prefetchNext(); // warm the (new) idle deck for the next boundary
    });
  }, [
    activeEl,
    idleEl,
    loadSlot,
    pollForRealSlot,
    clearFallbackTimer,
    prefetchNext,
    rampCrossfade,
    setCurrentBoth,
  ]);

  // Initial load: resume now-playing, else drain the queue.
  const bootstrap = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const np = await api.nowPlaying();
      if (np) {
        loadSlot(np, false, np.offset_sec ?? 0);
        if (isRealSlot(np)) void prefetchNext();
      } else {
        const next = await api.next();
        loadSlot(next, false);
        if (isLoopingBed(next)) pollForRealSlot();
        else if (isRealSlot(next)) void prefetchNext();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to start playout");
    } finally {
      setLoading(false);
    }
  }, [loadSlot, pollForRealSlot, prefetchNext]);

  useEffect(() => {
    void bootstrap();
    return () => {
      clearFallbackTimer();
      // Release the analysis graphs on unmount (e.g. switching to Admin) so we
      // don't leak an AudioContext each time the player remounts.
      void audioCtxRef.current?.close().catch(() => undefined);
      audioCtxRef.current = null;
      analyserRef.current = null;
      rewindElRef.current?.pause();
      void rewindCtxRef.current?.close().catch(() => undefined);
      rewindCtxRef.current = null;
      rewindAnalyserRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Progress heartbeat: persist position ~every 3s while we have a real slot and
  // are actually playing. While the fallback bed bridges a gap we don't beat the
  // real playhead — pollForRealSlot keeps watch there.
  useEffect(() => {
    const id = window.setInterval(async () => {
      // LINCHPIN: never post progress while rewinding — it would rewrite
      // playout_state.current_slot_id/offset to the aired replay and corrupt the
      // live edge (and the coming-up rail). Gate on the ref (synchronous).
      if (modeRef.current !== "live") return;
      const np = currentRef.current;
      const el = activeEl();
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
          // Near the boundary: warm the next ready slot's audio so the seam can
          // crossfade, and nudge the worker to top up the buffer behind it.
          void prefetchNext();
          void api.renderTick().catch(() => undefined);
        }
      } catch {
        /* transient; next tick retries */
      }
    }, PROGRESS_INTERVAL_MS);
    return () => window.clearInterval(id);
  }, [activeEl, prefetchNext]);

  // Apply volume changes live to the sounding (active) deck. During a crossfade
  // the ramp owns the volumes, so we don't stomp them mid-fade.
  useEffect(() => {
    volumeRef.current = volume;
    if (!transitioning.current) {
      const el = soundingEl();
      if (el) el.volume = appliedVolume();
    }
    if (typeof window !== "undefined") {
      window.localStorage.setItem(VOLUME_KEY, String(volume));
    }
  }, [volume, soundingEl, appliedVolume]);

  // Duck the broadcast under a hotline call: ramp the active deck between full
  // and DUCK_FACTOR over ~380ms (a soft "turn the radio down" / back up).
  const setDucked = useCallback(
    (on: boolean) => {
      duckRef.current = on ? DUCK_FACTOR : 1;
      setDuckedState(on);
      if (transitioning.current) return; // the crossfade ramp will settle it
      const el = soundingEl(); // duck the replay too when rewinding
      if (!el) return;
      const from = el.volume;
      const to = appliedVolume();
      const start = performance.now();
      const step = (now: number) => {
        const p = Math.min(1, (now - start) / DUCK_RAMP_MS);
        el.volume = clampVol(from + (to - from) * p);
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    },
    [soundingEl, appliedVolume],
  );

  // Wire audio element events on BOTH decks. Handlers only act for the deck that
  // is currently active (so the outgoing deck's tail 'ended' during/after a
  // crossfade is ignored — the new deck is already driving the UI).
  useEffect(() => {
    const decks = [deckARef.current, deckBRef.current];

    const makeHandlers = (el: HTMLAudioElement) => {
      // Act only for the live active deck AND only in live mode — in rewind the
      // live decks are paused and deck R drives the UI, so every A/B handler
      // (offset, duration, play/pause, ended/error→advance) is gated off.
      const isActive = () => modeRef.current === "live" && el === activeEl();
      const onTime = () => {
        if (!isActive()) return;
        setOffsetSec(el.currentTime);
        // Crossfade trigger: near the end of a real, playing slot whose next
        // ready slot is already warmed in the idle deck.
        if (transitioning.current || !playingRef.current) return;
        const cur = currentRef.current;
        if (!isRealSlot(cur)) return;
        const dur = el.duration;
        if (!Number.isFinite(dur) || dur <= 0) return;
        const remaining = dur - el.currentTime;
        const warmed = prefetched.current;
        const inEl = idleEl();
        // The idle deck is "ready" once a next slot is warmed into it. Key on the
        // warmed slot id, NOT el.src — the DOM src getter returns an absolute URL
        // that never string-equals our relative mediaUrl() value.
        const ready = !!warmed && !!inEl;
        if (remaining <= CROSSFADE_SEC && ready) void startBoundary();
      };
      const onDuration = () => {
        if (!isActive()) return;
        setDurationSec(Number.isFinite(el.duration) ? el.duration : 0);
      };
      const onPlay = () => {
        if (!isActive()) return;
        playingRef.current = true;
        setPlaying(true);
      };
      const onPause = () => {
        if (!isActive()) return;
        playingRef.current = false;
        setPlaying(false);
      };
      const onEnded = () => {
        if (!isActive()) return;
        // If a crossfade already promoted the next deck, this is the outgoing
        // deck's tail — ignore. Otherwise advance the hard way (airs the slot).
        if (transitioning.current) return;
        const np = currentRef.current;
        if (np && isRealSlot(np)) {
          void advanceHard(np.slot_id);
        } else {
          void advanceHard();
        }
      };
      const onError = () => {
        if (!isActive()) return;
        const np = currentRef.current;
        if (!np) return;
        // A bad/missing slot audio shouldn't gap the stream — skip forward. A
        // real slot re-airs+advances; a broken evergreen re-polls the ladder.
        // (Looping-bed errors are left to pollForRealSlot.)
        if (!np.is_fallback && np.slot_id >= 0) {
          void advanceHard(np.slot_id);
        } else if (np.fallback_kind === "evergreen") {
          void advanceHard();
        }
      };
      return { onTime, onDuration, onPlay, onPause, onEnded, onError };
    };

    const wired = decks
      .filter((el): el is HTMLAudioElement => !!el)
      .map((el) => {
        const h = makeHandlers(el);
        el.addEventListener("timeupdate", h.onTime);
        el.addEventListener("durationchange", h.onDuration);
        el.addEventListener("loadedmetadata", h.onDuration);
        el.addEventListener("play", h.onPlay);
        el.addEventListener("pause", h.onPause);
        el.addEventListener("ended", h.onEnded);
        el.addEventListener("error", h.onError);
        return { el, h };
      });

    return () => {
      for (const { el, h } of wired) {
        el.removeEventListener("timeupdate", h.onTime);
        el.removeEventListener("durationchange", h.onDuration);
        el.removeEventListener("loadedmetadata", h.onDuration);
        el.removeEventListener("play", h.onPlay);
        el.removeEventListener("pause", h.onPause);
        el.removeEventListener("ended", h.onEnded);
        el.removeEventListener("error", h.onError);
      }
    };
  }, [activeEl, idleEl, advanceHard, startBoundary]);

  const play = useCallback(() => {
    if (modeRef.current === "rewind") {
      const r = rewindElRef.current;
      if (!r) return;
      ensureRewindGraph();
      void r.play().catch(() => undefined);
      return;
    }
    const el = activeEl();
    if (!el) return;
    wantsToPlay.current = true;
    // This click is a user gesture — build/resume the analysis graph so the
    // visualizer can go live. Tap both decks BEFORE starting so we never reroute
    // a sounding element. If it fails, playback proceeds and the viz stays animated.
    ensureAudioGraph();
    void el.play().catch((e) => {
      setError(e instanceof Error ? e.message : "Playback blocked");
    });
  }, [activeEl, ensureAudioGraph, ensureRewindGraph]);

  const pause = useCallback(() => {
    if (modeRef.current === "rewind") {
      rewindElRef.current?.pause();
      return;
    }
    wantsToPlay.current = false;
    activeEl()?.pause();
  }, [activeEl]);

  const toggle = useCallback(() => {
    if (playingRef.current) pause();
    else play();
  }, [play, pause]);

  const skip = useCallback(() => {
    const np = currentRef.current;
    if (np && isRealSlot(np)) {
      void advanceHard(np.slot_id);
    } else {
      void advanceHard();
    }
  }, [advanceHard]);

  const reload = useCallback(() => {
    void bootstrap();
  }, [bootstrap]);

  const setVolume = useCallback((v: number) => {
    setVolumeState(clampVol(v));
  }, []);

  // ---- Rewind / earlier-tonight controls -----------------------------------

  const loadHistory = useCallback(async () => {
    try {
      const h = await api.history(20);
      historyRef.current = h;
      setHistory(h);
    } catch {
      /* keep the prior list */
    }
  }, []);

  // Replay an aired segment on deck R, with a synthesized NowPlaying so the card
  // renders verbatim. Never touches the live decks/crossfade/heartbeat.
  const playPast = useCallback(
    (item: HistoryItem, index: number) => {
      const el = rewindElRef.current;
      if (!el) return;
      const np: NowPlaying = {
        slot_id: item.slot_id,
        seq: item.seq,
        show_id: item.show_id,
        show_name: item.show_name,
        show_type: item.show_type,
        intent: item.intent,
        script: item.script as NowPlaying["script"],
        audio_path: item.audio_path,
        duration_sec: item.duration_sec,
        offset_sec: 0,
        is_fallback: false,
        music_track_id: item.music_track_id,
        track_title: item.track_title,
        track_mood: item.track_mood,
        track_genre: item.track_genre,
      };
      setCurrentBoth(np);
      rewindIndexRef.current = index;
      setRewindIndex(index);
      setError(null);
      el.loop = false;
      el.muted = false;
      el.volume = appliedVolume();
      const src = mediaUrl(item.audio_path);
      if (el.src !== src) el.src = src;
      el.load();
      ensureRewindGraph(); // within the click gesture: resumes ctx + taps deck R
      void el.play().catch(() => setPlaying(false));
    },
    [appliedVolume, ensureRewindGraph, setCurrentBoth],
  );

  const enterRewindMode = useCallback(() => {
    if (modeRef.current === "rewind") return;
    liveSnapshotRef.current = { wasPlaying: wantsToPlay.current };
    modeRef.current = "rewind";
    setMode("rewind");
    // Freeze the live edge: pause both live decks (do NOT reload — Return-to-live
    // re-derives the edge from the backend rather than trusting a stale element).
    deckARef.current?.pause();
    deckBRef.current?.pause();
  }, []);

  // Jump straight to a clicked "Earlier tonight" item.
  const enterHistory = useCallback(
    (slotId: number) => {
      if (transitioning.current || rewindBusyRef.current) return;
      rewindBusyRef.current = true;
      try {
        const list = historyRef.current;
        const idx = list.findIndex((h) => h.slot_id === slotId);
        if (idx < 0) return;
        enterRewindMode();
        playPast(list[idx], idx);
      } finally {
        rewindBusyRef.current = false;
      }
    },
    [enterRewindMode, playPast],
  );

  // ⏮ older: from live, the newest aired slot strictly older than now-playing;
  // in rewind, step one older in the history list.
  const rewindPrev = useCallback(() => {
    if (transitioning.current || rewindBusyRef.current) return;
    const list = historyRef.current;
    if (list.length === 0) return;
    rewindBusyRef.current = true;
    try {
      if (modeRef.current === "live") {
        const cur = currentRef.current;
        const curSeq = cur && cur.seq != null ? cur.seq : Infinity;
        let idx = list.findIndex((h) => h.seq < curSeq);
        if (idx < 0) idx = 0;
        enterRewindMode();
        playPast(list[idx], idx);
      } else {
        const next = (rewindIndexRef.current ?? -1) + 1; // older
        if (next < list.length) playPast(list[next], next);
      }
    } finally {
      rewindBusyRef.current = false;
    }
  }, [enterRewindMode, playPast]);

  // Rejoin the live edge: stop deck R, re-derive now-playing via the SAME
  // bootstrap() used on mount (no bespoke resume code), then resume if we were
  // playing live when we left.
  const returnToLive = useCallback(() => {
    rewindBusyRef.current = true;
    const r = rewindElRef.current;
    if (r) {
      r.pause();
      r.removeAttribute("src");
      r.load();
    }
    modeRef.current = "live";
    setMode("live");
    rewindIndexRef.current = null;
    setRewindIndex(null);
    void bootstrap().then(() => {
      if (liveSnapshotRef.current?.wasPlaying) {
        wantsToPlay.current = true;
        play();
      }
      liveSnapshotRef.current = null;
      void loadHistory(); // a slot may have aired while browsing
      rewindBusyRef.current = false;
    });
  }, [bootstrap, play, loadHistory]);

  // ⏭ newer (toward live); stepping past the newest rejoins live.
  const rewindNext = useCallback(() => {
    if (modeRef.current !== "rewind") return;
    const cur = rewindIndexRef.current;
    if (cur === null) return;
    const prev = cur - 1; // newer
    if (prev < 0) {
      returnToLive();
      return;
    }
    if (rewindBusyRef.current) return;
    rewindBusyRef.current = true;
    try {
      playPast(historyRef.current[prev], prev);
    } finally {
      rewindBusyRef.current = false;
    }
  }, [playPast, returnToLive]);

  // Deck R's OWN events (rewind-only) — drive the position/playing UI off the
  // replay and step through history on end/error. Never reach the live machine.
  useEffect(() => {
    const el = rewindElRef.current;
    if (!el) return;
    const onTime = () => {
      if (modeRef.current === "rewind") setOffsetSec(el.currentTime);
    };
    const onDuration = () => {
      if (modeRef.current === "rewind")
        setDurationSec(Number.isFinite(el.duration) ? el.duration : 0);
    };
    const onPlay = () => {
      if (modeRef.current === "rewind") {
        playingRef.current = true;
        setPlaying(true);
      }
    };
    const onPause = () => {
      if (modeRef.current === "rewind") {
        playingRef.current = false;
        setPlaying(false);
      }
    };
    const onEnded = () => {
      if (modeRef.current === "rewind") rewindNext();
    };
    const onError = () => {
      if (modeRef.current === "rewind") rewindNext(); // skip a broken aired clip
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
  }, [rewindNext]);

  // Load the history feed once on mount so the "Earlier tonight" rail + ⏮ are ready.
  useEffect(() => {
    void loadHistory();
  }, [loadHistory]);

  return {
    deckARef,
    deckBRef,
    rewindElRef,
    current,
    playing,
    offsetSec,
    durationSec,
    readyAheadSeconds,
    volume,
    prefetchedSlotId,
    crossfading,
    ducked,
    mode,
    history,
    rewindIndex,
    loading,
    error,
    play,
    pause,
    toggle,
    skip,
    reload,
    setVolume,
    setDucked,
    getAnalyser,
    getRewindAnalyser,
    loadHistory,
    enterHistory,
    rewindPrev,
    rewindNext,
    returnToLive,
  };
}
