import { useState } from "react";
import { usePlayhead } from "../hooks/usePlayhead";
import { Player } from "../components/Player";
import { ComingUp } from "../components/ComingUp";
import { BufferMeter } from "../components/BufferMeter";
import { HotlineButton } from "../components/HotlineButton";

// The listener view: the on-air transport on the left, the buffer/coming-up/
// hotline rail on the right. One <audio> element lives inside <Player>.

export function PlayerPage() {
  const playhead = usePlayhead();
  // bump to refresh the coming-up rail right after a render-now action
  const [refreshKey, setRefreshKey] = useState(0);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[2fr_1fr]">
      <div>
        <Player
          playhead={playhead}
          onActivity={() => setRefreshKey((k) => k + 1)}
        />
      </div>
      <aside className="space-y-5">
        <BufferMeter />
        <ComingUp limit={6} refreshKey={refreshKey} />
        <HotlineButton />
      </aside>
    </div>
  );
}
