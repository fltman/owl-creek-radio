import { useEffect } from "react";
import { usePlayhead } from "../hooks/usePlayhead";
import { useHotline } from "../hooks/useHotline";
import { Player } from "../components/Player";
import { ComingUp } from "../components/ComingUp";
import { EarlierTonight } from "../components/EarlierTonight";
import { SignalCard } from "../components/SignalCard";
import { HotlineButton } from "../components/HotlineButton";

// The listener view: the on-air transport on the left; the signal strip, the
// coming-up rail and the hotline on the right. Two <audio> decks live inside
// <Player>. Operator tooling (buffer console, render-now) lives in Admin — the
// listener never sees the kitchen. The hotline owns one conversation session up
// here so a call can duck the broadcast.

export function PlayerPage() {
  const playhead = usePlayhead();
  const hotline = useHotline();

  // Turn the radio down while the listener is on the hotline, back up on hang-up.
  useEffect(() => {
    playhead.setDucked(hotline.live);
  }, [hotline.live, playhead.setDucked]);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-[2fr_1fr]">
      {/* min-w-0 lets each grid column shrink below its content's intrinsic
          width — without it a long, non-wrapping script/ticker forces the 2fr
          column wider than its share, blowing past max-w-6xl and pushing the
          rail off-screen (horizontal page scroll). */}
      <div className="min-w-0">
        <Player playhead={playhead} />
      </div>
      <aside className="min-w-0 space-y-5">
        <SignalCard ducked={playhead.ducked} />
        <ComingUp limit={6} />
        <EarlierTonight playhead={playhead} />
        <HotlineButton hotline={hotline} />
      </aside>
    </div>
  );
}
