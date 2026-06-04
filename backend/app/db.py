"""Thin sqlite3 connection helper (no ORM).

Every connection is opened with the contract PRAGMAs:
``journal_mode=WAL``, ``foreign_keys=ON``, ``busy_timeout=5000`` and a
``sqlite3.Row`` row factory so rows behave like dicts.

There is a process-wide ``get_connection()`` (used by services and scripts) and
a FastAPI dependency ``get_db()`` that yields a request-scoped connection and
closes it afterward.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .config import settings


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    """Open a new sqlite3 connection with PRAGMAs + Row factory applied."""
    path = Path(db_path) if db_path is not None else settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        check_same_thread=False,
        isolation_level=None,  # autocommit; we manage transactions explicitly when needed
    )
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn)
    return conn


def get_connection() -> sqlite3.Connection:
    """Convenience: a fresh connection to the configured DB (caller closes)."""
    return connect()


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: yields a request-scoped connection, closes after."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


# ---- small query helpers --------------------------------------------------


def fetchone(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
    cur = conn.execute(sql, params)
    return cur.fetchone()


def fetchall(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    cur = conn.execute(sql, params)
    return cur.fetchall()


def execute(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
    return conn.execute(sql, params)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None
