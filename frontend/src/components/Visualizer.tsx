import { useEffect, useRef } from "react";

// A slightly-retro on-air display that stands in for the script: a spectrum
// analyzer with falling peak-hold caps plus a swinging VU needle. It's animated
// (organic layered motion that comes alive while playing and settles to an idle
// shimmer when paused) rather than tapping the audio graph — so it never risks
// the crossfading playback. Warm amber→teal, faint scanlines, a glassy bezel.

interface Props {
  playing: boolean;
  /** Tint the glow toward the card's accent (amber on-air vs teal music). */
  accent?: "amber" | "teal";
  /** Live audio analyser (from usePlayhead). When present the bars follow the
      real signal; when null (before first play) it animates. */
  getAnalyser?: () => AnalyserNode | null;
}

const BARS = 36;
const AMBER = "#e6a24a";
const TEAL = "#4fb8b0";

export function Visualizer({ playing, accent = "amber", getAnalyser }: Props) {
  const specRef = useRef<HTMLCanvasElement>(null);
  const dialRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef(0);

  const heights = useRef<number[]>(Array(BARS).fill(0));
  const peaks = useRef<number[]>(Array(BARS).fill(0));
  const activity = useRef(0);
  const needle = useRef(0);
  const freq = useRef<Uint8Array<ArrayBuffer> | null>(null);
  const playingRef = useRef(playing);
  playingRef.current = playing;
  const getAnalyserRef = useRef(getAnalyser);
  getAnalyserRef.current = getAnalyser;

  useEffect(() => {
    let start = 0;

    const fitCanvas = (cv: HTMLCanvasElement) => {
      const dpr = window.devicePixelRatio || 1;
      const w = cv.clientWidth;
      const h = cv.clientHeight;
      if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
      }
      const ctx = cv.getContext("2d");
      if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      return { ctx, w, h };
    };

    const draw = (ts: number) => {
      if (!start) start = ts;
      const t = (ts - start) / 1000;

      // Ease the overall "aliveness" toward playing / idle.
      const target = playingRef.current ? 1 : 0.06;
      activity.current += (target - activity.current) * 0.05;
      const a = activity.current;

      // ---- spectrum ---------------------------------------------------------
      const spec = specRef.current;
      if (spec) {
        const { ctx, w, h } = fitCanvas(spec);
        if (ctx) {
          ctx.clearRect(0, 0, w, h);
          const gap = 2;
          const bw = (w - gap * (BARS - 1)) / BARS;
          let levelSum = 0;

          // Live signal when the analyser graph is up; else animated fallback.
          const analyser = getAnalyserRef.current?.() ?? null;
          let live: Uint8Array<ArrayBuffer> | null = null;
          if (analyser) {
            if (!freq.current || freq.current.length !== analyser.frequencyBinCount) {
              freq.current = new Uint8Array(new ArrayBuffer(analyser.frequencyBinCount));
            }
            analyser.getByteFrequencyData(freq.current);
            live = freq.current;
          }

          for (let i = 0; i < BARS; i++) {
            let tgt: number;
            if (live) {
              // Map each bar to a power-skewed slice of the lower ~70% of bins
              // (where the music lives); lift quiet detail with a gentle curve.
              const bins = live.length;
              const usable = Math.max(1, Math.floor(bins * 0.72));
              const lo = Math.floor(Math.pow(i / BARS, 1.45) * usable);
              const hi = Math.max(
                lo + 1,
                Math.floor(Math.pow((i + 1) / BARS, 1.45) * usable),
              );
              let s = 0;
              for (let j = lo; j < hi; j++) s += live[j];
              tgt = Math.pow(s / (hi - lo) / 255, 0.85);
            } else {
              // Spectrum-shaped arch with layered organic motion (no real audio).
              const env = Math.pow(Math.sin(((i + 0.5) / BARS) * Math.PI), 0.7);
              const wob =
                (Math.sin(t * 4.0 + i * 0.9) +
                  Math.sin(t * 2.3 - i * 0.5 + 1.7) +
                  Math.sin(t * 6.1 + i * 1.7)) /
                3; // [-1, 1]
              tgt = a * env * (0.42 + 0.58 * (0.5 + 0.5 * wob));
            }

            heights.current[i] += (tgt - heights.current[i]) * 0.28;
            const hv = Math.max(0, Math.min(1, heights.current[i]));
            peaks.current[i] = Math.max(hv, peaks.current[i] - 0.011);
            levelSum += hv;

            const x = i * (bw + gap);
            const barH = hv * (h - 6);
            const grad = ctx.createLinearGradient(0, h, 0, 0);
            grad.addColorStop(0, AMBER);
            grad.addColorStop(1, TEAL);
            ctx.fillStyle = grad;
            ctx.globalAlpha = 0.55 + 0.45 * a;
            ctx.fillRect(x, h - barH, bw, barH);

            // falling peak-hold cap — the iconic retro detail.
            const py = h - peaks.current[i] * (h - 6) - 2;
            ctx.globalAlpha = 0.85;
            ctx.fillStyle = TEAL;
            ctx.fillRect(x, Math.max(0, py), bw, 2);
          }
          ctx.globalAlpha = 1;
          needle.current += (levelSum / BARS - needle.current) * 0.12;
        }
      }

      // ---- VU needle dial ---------------------------------------------------
      const dial = dialRef.current;
      if (dial) {
        const { ctx, w, h } = fitCanvas(dial);
        if (ctx) {
          ctx.clearRect(0, 0, w, h);
          const cx = w / 2;
          const cy = h - 6;
          const r = Math.min(w / 2 - 4, h - 12);
          const a0 = Math.PI * 1.18; // low (upper-left)
          const a1 = Math.PI * 1.82; // high (upper-right)

          // arc scale
          ctx.lineWidth = 2;
          ctx.strokeStyle = "rgba(120,140,150,0.35)";
          ctx.beginPath();
          ctx.arc(cx, cy, r, a0, a1);
          ctx.stroke();
          // ticks
          for (let k = 0; k <= 5; k++) {
            const ta = a0 + (a1 - a0) * (k / 5);
            const hot = k >= 4;
            ctx.strokeStyle = hot ? "rgba(196,73,63,0.8)" : "rgba(120,140,150,0.5)";
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(ta) * (r - 4), cy + Math.sin(ta) * (r - 4));
            ctx.lineTo(cx + Math.cos(ta) * r, cy + Math.sin(ta) * r);
            ctx.stroke();
          }
          // needle
          const lvl = Math.max(0, Math.min(1, needle.current * 1.6));
          const na = a0 + (a1 - a0) * lvl;
          ctx.strokeStyle = accent === "teal" ? TEAL : AMBER;
          ctx.lineWidth = 1.5;
          ctx.shadowColor = accent === "teal" ? TEAL : AMBER;
          ctx.shadowBlur = 6;
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.lineTo(cx + Math.cos(na) * (r - 2), cy + Math.sin(na) * (r - 2));
          ctx.stroke();
          ctx.shadowBlur = 0;
          // hub
          ctx.fillStyle = "rgba(20,27,34,1)";
          ctx.beginPath();
          ctx.arc(cx, cy, 3, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = "rgba(120,140,150,0.6)";
          ctx.lineWidth = 1;
          ctx.stroke();
        }
      }

      rafRef.current = requestAnimationFrame(draw);
    };

    rafRef.current = requestAnimationFrame(draw);
    return () => cancelAnimationFrame(rafRef.current);
  }, [accent]);

  return (
    <div className="relative mt-4 overflow-hidden rounded-lg border border-ink-500/60 bg-ink-900/70 p-3">
      {/* faint scanlines for the retro CRT feel */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-[0.12]"
        style={{
          backgroundImage:
            "repeating-linear-gradient(to bottom, rgba(255,255,255,0.5) 0px, rgba(255,255,255,0.5) 1px, transparent 1px, transparent 3px)",
        }}
      />
      <div className="relative flex items-stretch gap-3">
        <canvas ref={dialRef} className="h-20 w-16 shrink-0" aria-hidden="true" />
        <canvas ref={specRef} className="h-20 flex-1" aria-hidden="true" />
      </div>
    </div>
  );
}
