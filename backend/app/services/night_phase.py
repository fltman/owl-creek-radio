"""The arc of the night — an in-world "night phase" derived from the real hour.

Owl Creek free-runs by ``schedule_slots.seq`` and never schedules by a clock
(docs/03). This module is the one sanctioned reading of the wall clock, and it is
used ONLY as an *input* that shapes content, pacing and sound — never to order
the schedule. The point: over a long listen the station should audibly age — it
gets slower, stranger and more intimate toward the dead hours (2–4am) and thins
back toward dawn — instead of every lap of the wheel sounding identical at 3am
and 6pm.

A :class:`NightPhase` carries:
  * ``descriptor`` — woven into the writer prompt so the host knows how the night
    has aged (tone, intimacy, what the fog/light is doing);
  * ``music_tempo`` — a preferred track tempo (ease slower late);
  * Director pacing leans — longer music runs, fewer/no ads and sparser talk in
    the dead hours, a touch more talk early on.

Everything is pure given an hour, so it's free to unit-test; ``current_phase``
reads the local hour and ``phase_for_hour`` is the deterministic core.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class NightPhase:
    key: str
    label: str
    descriptor: str
    music_tempo: Optional[str]          # 'slow' | 'mid' | None (no strong lean)
    min_music_between_talk: int          # songs that must sit between talk breaks
    min_slots_between_ads: int           # spacing floor between ad stopsets
    allow_ads: bool                      # the dead hours can drop ads entirely
    talk_ratio: float                    # talk share of airtime (ratio cadence)
    music_ratio: float                   # music share of airtime


# The six phases, tuned so the night has a felt shape: companionable at dusk,
# settling through the evening, close and slow deep in the night, strangest and
# sparsest in the dead hours, wistful toward dawn, and an uncanny low hum by day.
_PHASES: dict[str, NightPhase] = {
    "dusk": NightPhase(
        key="dusk",
        label="dusk",
        descriptor=(
            "The light is going out of the valley and the fog is just starting to "
            "come up the road. The evening is settling in — ease the one listener "
            "into the night, warm and unhurried."
        ),
        music_tempo="mid",
        min_music_between_talk=2,
        min_slots_between_ads=6,
        allow_ads=True,
        talk_ratio=0.22,
        music_ratio=0.55,
    ),
    "evening": NightPhase(
        key="evening",
        label="evening",
        descriptor=(
            "Full dark now, the fog up the valley and the streetlights gone soft. "
            "Settled and companionable — the night is young, but the dark is "
            "already paying attention."
        ),
        music_tempo="mid",
        min_music_between_talk=2,
        min_slots_between_ads=6,
        allow_ads=True,
        talk_ratio=0.24,
        music_ratio=0.55,
    ),
    "deep_night": NightPhase(
        key="deep_night",
        label="deep night",
        descriptor=(
            "Deep in the night. The fog is thick on the studio glass and the town "
            "is asleep; it's just you and the one listener now. Slow and close, "
            "voice low — let the silences sit a little longer."
        ),
        music_tempo="slow",
        min_music_between_talk=3,
        min_slots_between_ads=8,
        allow_ads=True,
        talk_ratio=0.18,
        music_ratio=0.62,
    ),
    "dead_hours": NightPhase(
        key="dead_hours",
        label="the dead hours",
        descriptor=(
            "The dead hours — the strangest, stillest stretch of the night, near "
            "the 2:53 mark. Speak even more slowly and even closer; leave longer "
            "silences and let thoughts trail off. The uncanny is nearest now, "
            "received with total calm. You and the listener are the only two awake "
            "in the world."
        ),
        music_tempo="slow",
        min_music_between_talk=4,
        min_slots_between_ads=10_000,   # effectively: no ad stopsets in the dead hours
        allow_ads=False,
        talk_ratio=0.14,
        music_ratio=0.70,
    ),
    "predawn": NightPhase(
        key="predawn",
        label="toward dawn",
        descriptor=(
            "The night is thinning toward dawn — a first grey at the edges, the "
            "fog beginning to settle back into the firs. Tender and a little "
            "wistful, the long night nearly through; carry the listener gently "
            "toward morning."
        ),
        music_tempo="slow",
        min_music_between_talk=3,
        min_slots_between_ads=8,
        allow_ads=True,
        talk_ratio=0.18,
        music_ratio=0.62,
    ),
    "daylight": NightPhase(
        key="daylight",
        label="daylight",
        descriptor=(
            "It is daylight, and KOWL is somehow still on the air — which it "
            "shouldn't quite be. Lower and stranger now, like a station holding "
            "the frequency through a day that doesn't entirely belong to it; the "
            "fog waits out in the firs for the evening to come back."
        ),
        music_tempo=None,
        min_music_between_talk=2,
        min_slots_between_ads=6,
        allow_ads=True,
        talk_ratio=0.16,
        music_ratio=0.66,
    ),
}

# Local-hour → phase key. Contiguous, covers all 24 hours. The night is the
# heart of the station; daylight is the long quiet hum between nights.
#   22,23,0,1 deep_night · 2,3 dead_hours · 4,5 predawn · 6–16 daylight ·
#   17,18 dusk · 19,20,21 evening
def phase_for_hour(hour: int) -> NightPhase:
    h = int(hour) % 24
    if h in (2, 3):
        key = "dead_hours"
    elif h in (4, 5):
        key = "predawn"
    elif 6 <= h <= 16:
        key = "daylight"
    elif h in (17, 18):
        key = "dusk"
    elif 19 <= h <= 21:
        key = "evening"
    else:  # 22, 23, 0, 1
        key = "deep_night"
    return _PHASES[key]


def current_phase(now: Optional[datetime] = None) -> NightPhase:
    """The phase for the local wall-clock hour (the only clock read in the app)."""
    now = now or datetime.now()
    return phase_for_hour(now.hour)


def approx_time_phrase(now: Optional[datetime] = None) -> str:
    """A natural, fuzzy spoken time the host can ground itself in.

    Rounded to the nearest five minutes and softened to "about …" so it reads as
    a person glancing at a clock, not a readout. Daypart wording leans nocturnal.
    """
    now = now or datetime.now()
    h, m = now.hour, now.minute
    m = (round(m / 5) * 5) % 60
    if m == 0 and now.minute > 30:
        h = (h + 1) % 24  # rounded up past the hour
    h12 = h % 12 or 12
    if 0 <= h <= 4:
        part = "in the small hours"
    elif 5 <= h <= 11:
        part = "in the morning"
    elif 12 <= h <= 16:
        part = "in the afternoon"
    elif 17 <= h <= 20:
        part = "in the evening"
    else:
        part = "at night"
    mm = f"{m:02d}"
    return f"about {h12}:{mm} {part}"
