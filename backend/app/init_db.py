"""Idempotent database + media-directory initialization.

The DDL in ``schema.sql`` uses plain ``CREATE TABLE`` (not ``IF NOT EXISTS``)
and seeds the three singletons, so applying it twice would error. We guard the
whole apply on the presence of a sentinel table (``station_context``): if it
already exists we assume the schema is in place and do nothing.

``ensure_dirs()`` creates the media subtrees the renderer writes into.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import BACKEND_DIR, settings
from .db import connect

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# Tables/indexes added AFTER the original sentinel-guarded schema shipped. The
# sentinel guard (``station_context`` exists → skip apply) means existing DBs
# never re-run schema.sql, so any later additions must be ensured idempotently
# with CREATE … IF NOT EXISTS on every startup. Keep this in lockstep with the
# corresponding DDL in schema.sql (the source of truth for fresh DBs).
EVERGREENS_DDL = (
    """
    CREATE TABLE IF NOT EXISTS evergreens (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        topic           TEXT,
        title           TEXT,
        script          TEXT,
        voice_id        TEXT,
        audio_path      TEXT,
        duration_sec    INTEGER,
        status          TEXT    NOT NULL DEFAULT 'ready' CHECK (status IN
                          ('generating','ready','failed')),
        play_count      INTEGER NOT NULL DEFAULT 0,
        last_played_at  TEXT,
        created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now'))
    );
    """,
    "CREATE INDEX IF NOT EXISTS idx_evergreens_rotation "
    "ON evergreens(status, last_played_at);",
)


def schema_applied(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='station_context'"
    ).fetchone()
    return row is not None


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def ensure_music_rotation_columns(conn: sqlite3.Connection) -> None:
    """Phase-4 rotation: add ``play_count`` + ``last_played_at`` to music_tracks.

    Guarded by ``PRAGMA table_info`` so it's idempotent on already-migrated DBs
    (mirrors the phase-2.5 ``ensure_migrations`` discipline). The same columns are
    in ``schema.sql`` for fresh databases; this back-fills the sentinel-guarded
    existing one. A least-recently-played index is added IF NOT EXISTS.
    """
    cols = _column_names(conn, "music_tracks")
    if "play_count" not in cols:
        conn.execute(
            "ALTER TABLE music_tracks ADD COLUMN play_count INTEGER NOT NULL DEFAULT 0"
        )
    if "last_played_at" not in cols:
        conn.execute("ALTER TABLE music_tracks ADD COLUMN last_played_at TEXT")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_music_rotation "
        "ON music_tracks(role, status, last_played_at)"
    )


def ensure_station_setting_column(conn: sqlite3.Connection) -> None:
    """Add the world-bible ``setting`` column to ``station_context``.

    The writer prompt injects this gazetteer of named places/objects/omens so the
    host can be sensory and specific about real Glassfall places, not invent them
    (``llm._station_document``). Also in ``schema.sql`` for fresh DBs; this
    back-fills the sentinel-guarded existing one. PRAGMA-guarded → idempotent. The
    value itself is (re)populated by ``scripts/seed_demo.py``.
    """
    if "setting" not in _column_names(conn, "station_context"):
        conn.execute("ALTER TABLE station_context ADD COLUMN setting TEXT")


def ensure_hotline_provisional_columns(conn: sqlite3.Connection) -> None:
    """Phase-5 hotline: add a ``provisional`` flag to ``tips`` + ``song_requests``.

    A client-tool (mid-call) intake writes ``provisional=1``; the durable post-call
    webhook reconciles in place (``provisional=0``) keyed on ``conversation_id`` so
    the two hotline paths never double-inject one logical tip/request. The columns
    are also in ``schema.sql`` for fresh DBs; this back-fills the sentinel-guarded
    existing one. Guarded by ``PRAGMA table_info`` so it's idempotent.
    """
    for table in ("tips", "song_requests"):
        if "provisional" not in _column_names(conn, table):
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN provisional "
                "INTEGER NOT NULL DEFAULT 0 CHECK (provisional IN (0,1))"
            )


def ensure_dirs() -> None:
    """Create data/ and data/media/{slots,music,fallback,evergreens}/ if missing."""
    media = settings.media_dir
    for sub in ("slots", "music", "fallback", "evergreens"):
        (media / sub).mkdir(parents=True, exist_ok=True)
    # DB parent dir (data/)
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)


def ensure_migrations(conn: sqlite3.Connection) -> None:
    """Idempotently apply post-sentinel schema additions on every startup.

    The whole ``schema.sql`` is guarded by the ``station_context`` sentinel, so
    tables added later (the phase-2.5 ``evergreens`` pool) — and columns added
    later (the phase-4 music rotation fields) — would never reach an existing DB.
    Each statement here is ``IF NOT EXISTS`` / pragma-guarded and safe to run on
    both fresh and already-migrated databases.
    """
    for stmt in EVERGREENS_DDL:
        conn.execute(stmt)
    ensure_music_rotation_columns(conn)
    ensure_hotline_provisional_columns(conn)
    ensure_station_setting_column(conn)


def apply_schema(conn: sqlite3.Connection) -> bool:
    """Apply schema.sql once. Returns True if it was applied, False if skipped."""
    if schema_applied(conn):
        return False
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(sql)
    return True


def init_db(db_path: Path | str | None = None) -> bool:
    """Ensure dirs + schema + post-sentinel migrations. Returns True if the base
    schema was freshly applied.

    Safe to call repeatedly (on every app startup). ``ensure_migrations`` runs
    unconditionally so additions made after the sentinel-guarded base schema
    (e.g. the ``evergreens`` pool) reach already-initialized databases too.
    """
    ensure_dirs()
    conn = connect(db_path)
    try:
        applied = apply_schema(conn)
        ensure_migrations(conn)
        return applied
    finally:
        conn.close()


if __name__ == "__main__":  # pragma: no cover
    applied = init_db()
    print(f"init_db: schema {'applied' if applied else 'already present'} at {settings.db_path}")
    print(f"media dir: {settings.media_dir}")
    print(f"backend dir: {BACKEND_DIR}")
