import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { NightPhaseInfo } from "../api/types";

// The listener-facing "you're tuned in" strip: a soft on-air pulse and the
// in-world time of night (arc-of-the-night), refreshed quietly. No buffer
// percentages, slot counts or worker controls — that operator console lives in
// Admin. When the listener is on the hotline the broadcast ducks, and this says
// so, in character.

interface Props {
  ducked?: boolean;
}

export function SignalCard({ ducked = false }: Props) {
  const [night, setNight] = useState<NightPhaseInfo | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      api
        .nightPhase()
        .then((n) => {
          if (alive) setNight(n);
        })
        .catch(() => undefined);
    void load();
    const t = window.setInterval(load, 60_000); // the night ages slowly
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, []);

  return (
    <div className="panel-pad">
      <div className="flex items-center gap-3">
        <span className="relative flex h-2.5 w-2.5 shrink-0" aria-hidden="true">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-signal-red/50" />
          <span className="relative inline-flex h-2.5 w-2.5 rounded-full bg-signal-red" />
        </span>
        <div className="min-w-0">
          <div className="text-[11px] font-semibold uppercase tracking-[0.3em] text-signal-red/90">
            On the air
          </div>
          <div className="mt-0.5 text-sm text-fog-300">
            {night ? (
              <>
                <span className="capitalize text-fog-200">{night.label}</span>
                {night.time_phrase && (
                  <span className="text-fog-400"> · {night.time_phrase}</span>
                )}
              </>
            ) : (
              "finding the signal…"
            )}
          </div>
        </div>
      </div>

      {ducked && (
        <p className="mt-2 text-[11px] italic text-amber-glow/80">
          Turned down low while you're on the line…
        </p>
      )}
    </div>
  );
}
