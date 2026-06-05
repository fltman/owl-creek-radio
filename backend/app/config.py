"""Application settings loaded from the repo-root .env via pydantic-settings.

The authoritative env file lives at the repository root
(``interactive-radiostation/.env``), two directories above this module
(``backend/app/config.py`` → ``backend/`` → repo root). We point ``env_file``
there explicitly so the backend reads the same secrets regardless of the
process working directory.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/app/config.py -> backend/app -> backend -> repo root
APP_DIR = Path(__file__).resolve().parent
BACKEND_DIR = APP_DIR.parent
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # --- OpenRouter (LLM: writer + Director) ---
    OPENROUTER_API_KEY: str = ""
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
    WRITER_MODEL: str = "google/gemini-3.5-flash"
    DIRECTOR_MODEL: str = "google/gemini-3.5-flash"

    # --- ElevenLabs (TTS + Music + Conversational AI) ---
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_TTS_MODEL: str = "eleven_v3"
    ELEVENLABS_MUSIC_MODEL: str = "music_v2"
    ELEVENLABS_MUSIC_OUTPUT_FORMAT: str = "mp3_44100_128"
    ELEVENLABS_AGENT_ID: str = ""
    ELEVENLABS_WEBHOOK_SECRET: str = ""

    # --- Storage / media ---
    DATABASE_URL: str = "sqlite:///./data/station.db"
    MEDIA_DIR: str = "./data/media"
    FFMPEG_PATH: str = "/opt/homebrew/bin/ffmpeg"
    FALLBACK_BED_PATH: str = "fallback/bed_loop.mp3"

    # --- Render / scheduler tuning ---
    RENDER_BUFFER_SECONDS: int = 600
    SCHEDULE_PLAN_AHEAD: int = 12
    RENDER_WORKER_ENABLED: bool = True
    RENDER_CONCURRENCY: int = 1
    # Zero-cost live-loop testing: skip all LLM/TTS/Music API calls and synthesize
    # a placeholder segment with ffmpeg instead. Exercises the SAME status
    # transitions + file output as a real render. Default off (real renders).
    RENDER_DRY_RUN: bool = False
    # Phase-4 on-demand ElevenLabs Music v2 generation for UNMATCHED song
    # requests. Default on for prod, but the paid call is ALSO hard-gated behind
    # RENDER_DRY_RUN (a dry-run/test render must never spend money), so flipping
    # this off is a second, explicit kill-switch for the paid generation path.
    MUSIC_GEN_ENABLED: bool = True

    # --- Web ---
    API_PORT: int = 8090
    CORS_ORIGINS: str = "http://localhost:5180"

    # --- Frontend echoes (unused by backend, present so extra="ignore" is not needed for them) ---
    VITE_API_BASE: str = "http://localhost:8090"
    VITE_ELEVENLABS_AGENT_ID: str = ""

    # ---- Derived helpers -------------------------------------------------

    @property
    def db_path(self) -> Path:
        """Resolve DATABASE_URL (sqlite:///<path>) to an absolute filesystem path.

        Relative paths in the URL are resolved against BACKEND_DIR so the DB
        always lands at ``backend/data/station.db`` no matter the CWD.
        """
        url = self.DATABASE_URL
        prefix = "sqlite:///"
        raw = url[len(prefix):] if url.startswith(prefix) else url
        p = Path(raw)
        if not p.is_absolute():
            p = (BACKEND_DIR / p).resolve()
        return p

    @property
    def media_dir(self) -> Path:
        p = Path(self.MEDIA_DIR)
        if not p.is_absolute():
            p = (BACKEND_DIR / p).resolve()
        return p

    @property
    def fallback_bed_abspath(self) -> Path:
        return self.media_dir / self.FALLBACK_BED_PATH

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


# Module-level singleton for convenient imports.
settings = get_settings()
