"""Enum constants mirroring the CHECK constraints in schema.sql."""

from __future__ import annotations

from enum import Enum


class ShowType(str, Enum):
    news = "news"
    weather = "weather"
    commercial = "commercial"
    talk = "talk"
    music_block = "music_block"
    station_id = "station_id"


class DataSource(str, Enum):
    hotline_tips = "hotline_tips"
    song_requests = "song_requests"


class SlotStatus(str, Enum):
    planned = "planned"
    rendering = "rendering"
    ready = "ready"
    aired = "aired"
    failed = "failed"


class TipStatus(str, Enum):
    pending = "pending"
    used = "used"


class SongRequestStatus(str, Enum):
    pending = "pending"
    matched = "matched"
    generated = "generated"
    aired = "aired"


class MusicSource(str, Enum):
    library = "library"
    elevenlabs = "elevenlabs"


class MusicRole(str, Enum):
    bed = "bed"
    jingle = "jingle"
    station_id = "station_id"
    track = "track"
    stinger = "stinger"
    fallback = "fallback"


class MusicStatus(str, Enum):
    generating = "generating"
    ready = "ready"
    failed = "failed"


class MemoryEventKind(str, Enum):
    aired = "aired"
    caller = "caller"
    note = "note"
    request = "request"


class HotlineAction(str, Enum):
    add_song_request = "add_song_request"
    add_tip = "add_tip"
    add_shoutout = "add_shoutout"


class EvergreenStatus(str, Enum):
    generating = "generating"
    ready = "ready"
    failed = "failed"


class FallbackKind(str, Enum):
    """Which rung of the gap ladder a fallback ``/player/next`` payload came from.

    ``evergreen`` — a pre-rendered in-world community announcement (rung 2).
    ``bed``       — the ambient Fog Roll loop, the final fallback (rung 3).
    A real (non-fallback) slot carries no ``fallback_kind``.
    """

    evergreen = "evergreen"
    bed = "bed"


# Map a show type to the Director "role" vocabulary used by the clock wheel.
SHOW_TYPE_TO_ROLE: dict[str, str] = {
    "news": "NEWS",
    "weather": "WEATHER",
    "commercial": "COMMERCIAL",
    "talk": "TALK",
    "music_block": "MUSIC",
    "station_id": "STATION_ID",
}

# A "talk-like" set whose scripts are pure voice (no music bed in phase 1).
SPOKEN_TYPES = {"news", "weather", "commercial", "talk", "station_id"}
