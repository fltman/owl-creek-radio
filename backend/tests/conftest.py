"""Pytest fixtures: a temp SQLite DB + TestClient with the render worker off.

The DB is freshly schema-applied per test; the FastAPI dependency ``get_db`` is
overridden to hand out connections to the temp DB. The background render worker
is disabled (RENDER_WORKER_ENABLED) so tests are deterministic and offline.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Ensure backend/ is importable (so `import app...` works) regardless of CWD.
BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent
for p in (str(BACKEND_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """Point the app at a temp DB + temp media dir; return the db path."""
    db_file = tmp_path / "station.db"
    media = tmp_path / "media"
    (media / "slots").mkdir(parents=True)
    (media / "music").mkdir(parents=True)
    (media / "fallback").mkdir(parents=True)

    # Patch settings BEFORE importing app modules that read it.
    from app.config import settings

    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setattr(settings, "MEDIA_DIR", str(media))
    monkeypatch.setattr(settings, "RENDER_WORKER_ENABLED", False)

    from app.init_db import init_db

    init_db(db_file)
    return db_file


@pytest.fixture()
def conn(temp_db):
    from app.db import connect

    c = connect(temp_db)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture()
def client(temp_db, monkeypatch):
    """A TestClient wired to the temp DB, render worker disabled, no seeding."""
    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.db import connect

    # Override the get_db dependency to use the temp DB.
    def _override_get_db():
        c = connect(temp_db)
        try:
            yield c
        finally:
            c.close()

    # Skip auto-seed + fallback-bed synthesis in lifespan (worker is disabled via
    # RENDER_WORKER_ENABLED=False in temp_db) so API tests stay fast and offline.
    monkeypatch.setattr(main_mod, "_seed_if_empty", lambda: None)
    monkeypatch.setattr(main_mod, "_ensure_fallback_bed", lambda: None)

    app = main_mod.create_app()
    from app.db import get_db

    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as tc:
        yield tc
