"""Pydantic v2 DTOs for the REST contract in docs/02.

JSON columns (``voices``, ``data_sources``, intent/composition_log,
``station_memory.state``) are stored as TEXT in SQLite; routers serialize /
deserialize at the boundary so the API speaks native JSON.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from .enums import (
    DataSource,
    EvergreenStatus,
    FallbackKind,
    HotlineAction,
    MusicRole,
    MusicSource,
    ShowType,
)

# ---------------------------------------------------------------------------
# Station context
# ---------------------------------------------------------------------------


class StationContext(BaseModel):
    id: int = 1
    name: str = "Owl Creek Radio"
    call_sign: Optional[str] = None
    slogan: Optional[str] = None
    city: Optional[str] = None
    setting: Optional[str] = None
    mood: Optional[str] = None
    era: Optional[str] = None
    language: str = "en"
    on_air_rules: Optional[str] = None
    constraints: Optional[str] = None
    writer_model: str = "google/gemini-3.5-flash"
    director_model: str = "google/gemini-3.5-flash"
    updated_at: Optional[str] = None


class StationContextUpdate(BaseModel):
    """Partial update — only provided keys are written."""

    name: Optional[str] = None
    call_sign: Optional[str] = None
    slogan: Optional[str] = None
    city: Optional[str] = None
    setting: Optional[str] = None
    mood: Optional[str] = None
    era: Optional[str] = None
    language: Optional[str] = None
    on_air_rules: Optional[str] = None
    constraints: Optional[str] = None
    writer_model: Optional[str] = None
    director_model: Optional[str] = None


# ---------------------------------------------------------------------------
# Shows
# ---------------------------------------------------------------------------


class Show(BaseModel):
    id: int
    name: str
    type: ShowType
    voices: list[str] = Field(default_factory=list)
    prompt: str = ""
    data_sources: list[DataSource] = Field(default_factory=list)
    cadence: Optional[str] = None
    duration_sec: int = 180
    music_mood: Optional[str] = None
    enabled: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class ShowCreate(BaseModel):
    name: str
    type: ShowType
    voices: list[str] = Field(default_factory=list)
    prompt: str = ""
    data_sources: list[DataSource] = Field(default_factory=list)
    cadence: Optional[str] = None
    duration_sec: int = 180
    music_mood: Optional[str] = None
    enabled: bool = True


class ShowUpdate(BaseModel):
    name: Optional[str] = None
    type: Optional[ShowType] = None
    voices: Optional[list[str]] = None
    prompt: Optional[str] = None
    data_sources: Optional[list[DataSource]] = None
    cadence: Optional[str] = None
    duration_sec: Optional[int] = None
    music_mood: Optional[str] = None
    enabled: Optional[bool] = None


# ---------------------------------------------------------------------------
# Schedule slots
# ---------------------------------------------------------------------------


class Slot(BaseModel):
    id: int
    seq: float
    show_id: Optional[int] = None
    intent: Optional[Any] = None
    status: str = "planned"
    script: Optional[Any] = None
    audio_path: Optional[str] = None
    duration_sec: Optional[int] = None
    music_track_id: Optional[int] = None
    composition_log: Optional[Any] = None
    error: Optional[str] = None
    render_attempts: int = 0
    planned_at: Optional[str] = None
    rendered_at: Optional[str] = None
    aired_at: Optional[str] = None


class SlotCreate(BaseModel):
    show_id: int
    intent: Optional[Any] = None
    song_request_ids: Optional[list[int]] = None
    after_seq: Optional[float] = None


# ---------------------------------------------------------------------------
# Director
# ---------------------------------------------------------------------------


class DirectorPlanRequest(BaseModel):
    count: Optional[int] = None
    reason: Optional[str] = None


class DirectorPlanResponse(BaseModel):
    appended: int
    planned_total: int
    slots: list[Slot] = Field(default_factory=list)


class ClockWheelPosition(BaseModel):
    index: int
    role: str
    allow_inject: bool = True


# ---------------------------------------------------------------------------
# Render queue
# ---------------------------------------------------------------------------


class BufferHealth(BaseModel):
    ready_count: int = 0
    ready_seconds: float = 0
    target_seconds: float = 600
    planned_count: int = 0
    rendering_count: int = 0


class PlayheadInfo(BaseModel):
    current_slot_id: Optional[int] = None
    current_seq: Optional[float] = None
    offset_sec: float = 0
    ready_ahead_seconds: float = 0


class RenderStatus(BaseModel):
    worker_running: bool = False
    current_render_slot_id: Optional[int] = None
    buffer: BufferHealth = Field(default_factory=BufferHealth)
    playhead: PlayheadInfo = Field(default_factory=PlayheadInfo)
    gap_risk: bool = False
    last_error: Optional[str] = None


class RenderWorkerRequest(BaseModel):
    running: bool


# ---------------------------------------------------------------------------
# Player
# ---------------------------------------------------------------------------


class NowPlaying(BaseModel):
    slot_id: int
    seq: Optional[float] = None
    show_id: Optional[int] = None
    audio_path: Optional[str] = None
    audio_url: Optional[str] = None
    duration_sec: Optional[int] = None
    offset_sec: float = 0
    is_fallback: bool = False
    # When is_fallback: which rung of the gap ladder produced this payload
    # (``evergreen`` or ``bed``). None for a real airing slot. Backward compatible.
    fallback_kind: Optional[FallbackKind] = None
    title: Optional[str] = None
    # Set only for an evergreen fallback so the player can show a stable handle.
    evergreen_id: Optional[int] = None
    script: Optional[Any] = None


class NextSlot(BaseModel):
    # ``slot_id`` (not ``id``) to match NowPlaying + the frontend contract, so the
    # browser playhead reads ``np.slot_id`` consistently whether it loaded the
    # slot via /now-playing or /next. Negative for a fallback (bed -1, evergreen).
    slot_id: int
    seq: Optional[float] = None
    show_id: Optional[int] = None
    audio_path: Optional[str] = None
    audio_url: Optional[str] = None
    duration_sec: Optional[int] = None
    is_fallback: bool = False
    title: Optional[str] = None
    # Gap-ladder rung for fallbacks: ``evergreen`` (rung 2) or ``bed`` (rung 3).
    # None for a real ready slot. Existing fields are unchanged (backward compatible).
    fallback_kind: Optional[FallbackKind] = None
    # Present only for an evergreen fallback: a stable evergreen handle + a short
    # script excerpt for the "now playing" caption.
    evergreen_id: Optional[int] = None
    script_excerpt: Optional[str] = None


class ProgressRequest(BaseModel):
    slot_id: int
    offset_sec: float
    playing: bool = True


class ProgressResponse(BaseModel):
    ready_ahead_seconds: float = 0
    should_prefetch: bool = False


class ComingUpItem(BaseModel):
    # Field names mirror the frontend ComingUpItem DTO (slot_id / show_type) so
    # the playhead's prefetch warm-up and the coming-up rail read them directly.
    slot_id: int
    seq: float
    show_id: Optional[int] = None
    show_name: Optional[str] = None
    show_type: Optional[str] = None
    status: str
    intent: Optional[Any] = None
    duration_sec: Optional[int] = None
    # Surfaced for an upcoming music/dedication slot so the rail can show a ♪ + title.
    music_track_id: Optional[int] = None
    track_title: Optional[str] = None


class HistoryItem(BaseModel):
    """A recently-aired segment for the 'earlier tonight' / rewind feed. Carries
    enough show/track/script fields for the player to replay + render its card
    verbatim, plus a host-voiced ``recap`` one-liner for the list."""
    slot_id: int
    seq: float
    show_id: Optional[int] = None
    show_name: Optional[str] = None
    show_type: Optional[str] = None
    intent: Optional[Any] = None
    script: Optional[Any] = None
    audio_path: Optional[str] = None
    audio_url: Optional[str] = None
    duration_sec: Optional[int] = None
    music_track_id: Optional[int] = None
    track_title: Optional[str] = None
    track_mood: Optional[str] = None
    track_genre: Optional[str] = None
    aired_at: Optional[str] = None
    recap: Optional[str] = None


# ---------------------------------------------------------------------------
# Tips
# ---------------------------------------------------------------------------


class Tip(BaseModel):
    id: int
    topic: Optional[str] = None
    text: str
    caller_name: Optional[str] = None
    conversation_id: Optional[str] = None
    status: str = "pending"
    # True while only a mid-call client-tool row exists; the post-call webhook
    # reconciles it to False (phase 5). Lets the admin distinguish "live, may be
    # refined" tips from durably-confirmed ones.
    provisional: bool = False
    used_in_slot_id: Optional[int] = None
    created_at: Optional[str] = None


class TipCreate(BaseModel):
    text: str
    topic: Optional[str] = None
    caller_name: Optional[str] = None
    conversation_id: Optional[str] = None


class TipUpdate(BaseModel):
    topic: Optional[str] = None
    text: Optional[str] = None
    caller_name: Optional[str] = None
    status: Optional[str] = None


# ---------------------------------------------------------------------------
# Song requests
# ---------------------------------------------------------------------------


class SongRequest(BaseModel):
    id: int
    description: str
    title: Optional[str] = None
    artist: Optional[str] = None
    dedication: Optional[str] = None
    caller_name: Optional[str] = None
    is_explicit: bool = False
    conversation_id: Optional[str] = None
    status: str = "pending"
    # See Tip.provisional — set by the mid-call client tool, cleared by the
    # post-call webhook once the typed record is reconciled (phase 5).
    provisional: bool = False
    music_track_id: Optional[int] = None
    used_in_slot_id: Optional[int] = None
    created_at: Optional[str] = None


class SongRequestCreate(BaseModel):
    description: str
    title: Optional[str] = None
    artist: Optional[str] = None
    dedication: Optional[str] = None
    caller_name: Optional[str] = None
    is_explicit: bool = False
    conversation_id: Optional[str] = None


class SongRequestUpdate(BaseModel):
    description: Optional[str] = None
    title: Optional[str] = None
    artist: Optional[str] = None
    dedication: Optional[str] = None
    caller_name: Optional[str] = None
    is_explicit: Optional[bool] = None
    status: Optional[str] = None


class FulfillResponse(BaseModel):
    resolution: Literal["matched", "generating"]
    music_track_id: Optional[int] = None
    song_request_id: int


# ---------------------------------------------------------------------------
# Music
# ---------------------------------------------------------------------------


class MusicTrack(BaseModel):
    id: int
    source: MusicSource
    role: MusicRole = MusicRole.track
    title: Optional[str] = None
    mood: Optional[str] = None
    genre: Optional[str] = None
    tempo: Optional[str] = None
    bpm: Optional[int] = None
    is_instrumental: bool = True
    duration_sec: Optional[int] = None
    path: Optional[str] = None
    prompt: Optional[str] = None
    prompt_hash: Optional[str] = None
    composition_log: Optional[Any] = None
    status: str = "ready"
    output_format: Optional[str] = None
    created_at: Optional[str] = None


class MusicRegister(BaseModel):
    """Register an existing file (Suno-batch import)."""

    source: MusicSource = MusicSource.library
    role: MusicRole = MusicRole.track
    path: str
    title: Optional[str] = None
    mood: Optional[str] = None
    genre: Optional[str] = None
    tempo: Optional[str] = None
    bpm: Optional[int] = None
    is_instrumental: bool = True
    duration_sec: Optional[int] = None
    prompt: Optional[str] = None
    output_format: Optional[str] = None


class MusicGenerateRequest(BaseModel):
    prompt: str
    music_length_ms: int = Field(default=30000, ge=3000, le=600000)
    output_format: Optional[str] = None
    force_instrumental: bool = True
    role: MusicRole = MusicRole.track
    song_request_id: Optional[int] = None


class MusicStatusResponse(BaseModel):
    id: int
    status: str
    path: Optional[str] = None
    duration_sec: Optional[int] = None


# ---------------------------------------------------------------------------
# Evergreens (phase-2.5 gap-filler pool)
# ---------------------------------------------------------------------------


class Evergreen(BaseModel):
    """A pre-rendered in-world community announcement used to bridge buffer gaps."""

    id: int
    topic: Optional[str] = None
    title: Optional[str] = None
    script: Optional[str] = None
    voice_id: Optional[str] = None
    audio_path: Optional[str] = None
    audio_url: Optional[str] = None
    duration_sec: Optional[int] = None
    status: EvergreenStatus = EvergreenStatus.ready
    play_count: int = 0
    last_played_at: Optional[str] = None
    created_at: Optional[str] = None


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


class MemoryDoc(BaseModel):
    state: dict[str, Any] = Field(default_factory=dict)
    updated_at: Optional[str] = None
    recent_events: list["MemoryEvent"] = Field(default_factory=list)


class MemoryUpdate(BaseModel):
    state: dict[str, Any] = Field(default_factory=dict)


class MemoryEvent(BaseModel):
    id: Optional[int] = None
    kind: str
    slot_id: Optional[int] = None
    summary: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[str] = None


class MemoryEventCreate(BaseModel):
    kind: str
    slot_id: Optional[int] = None
    summary: Optional[str] = None
    data: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Hotline
# ---------------------------------------------------------------------------


class HotlineClientTool(BaseModel):
    action: HotlineAction
    conversation_id: str
    payload: dict[str, Any] = Field(default_factory=dict)


class HotlineClientToolResponse(BaseModel):
    ok: bool = True
    tip_id: Optional[int] = None
    song_request_id: Optional[int] = None
    spoken_confirmation: str = ""


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    ok: bool
    db: bool
    renderer: bool
    ffmpeg: bool


MemoryDoc.model_rebuild()
