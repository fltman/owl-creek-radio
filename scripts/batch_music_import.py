"""Import a batch of pre-built (Suno) music files into ``music_tracks``.

Suno has no official API, so the library is built OFFLINE and imported here.
Point this at a manifest JSON (list of track descriptors) or at a directory of
audio files; each becomes a ``source='library'`` row with role/mood/genre/tempo
tags and a measured duration.

Usage:
    python scripts/batch_music_import.py --manifest path/to/manifest.json
    python scripts/batch_music_import.py --dir path/to/audio --role bed --mood eerie

Manifest item shape:
    { "path": "library/owl_call.mp3", "role": "station_id", "title": "The Owl Call",
      "mood": "eerie", "genre": "doo-wop", "tempo": "slow", "is_instrumental": false }
``path`` is relative to MEDIA_DIR.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


def _import_item(conn: sqlite3.Connection, item: dict, media_dir: Path) -> int:
    from app.services.ffmpeg_mix import probe_duration

    rel = item["path"]
    abspath = media_dir / rel
    duration = item.get("duration_sec")
    if duration is None and abspath.exists():
        duration = round(probe_duration(abspath))
    cur = conn.execute(
        "INSERT INTO music_tracks (source, role, title, mood, genre, tempo, bpm, "
        "is_instrumental, duration_sec, path, prompt, status, output_format) "
        "VALUES ('library', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ready', ?)",
        (
            item.get("role", "track"),
            item.get("title"),
            item.get("mood"),
            item.get("genre"),
            item.get("tempo"),
            item.get("bpm"),
            1 if item.get("is_instrumental", True) else 0,
            duration,
            rel,
            item.get("prompt"),
            item.get("output_format"),
        ),
    )
    return int(cur.lastrowid)


def main() -> None:
    from app.config import settings
    from app.db import connect
    from app.init_db import init_db

    ap = argparse.ArgumentParser(description="Import library music into music_tracks")
    ap.add_argument("--manifest", type=str, help="JSON file: list of track descriptors")
    ap.add_argument("--dir", type=str, help="directory of audio files to import")
    ap.add_argument("--role", type=str, default="track")
    ap.add_argument("--mood", type=str, default=None)
    ap.add_argument("--genre", type=str, default=None)
    ap.add_argument("--tempo", type=str, default=None)
    args = ap.parse_args()

    init_db()
    media_dir = settings.media_dir
    conn = connect()
    imported = 0
    try:
        if args.manifest:
            items = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
            for it in items:
                _import_item(conn, it, media_dir)
                imported += 1
        elif args.dir:
            src = Path(args.dir)
            for f in sorted(src.glob("*")):
                if f.suffix.lower() not in (".mp3", ".wav", ".flac", ".m4a", ".ogg"):
                    continue
                rel = str(f.relative_to(media_dir)) if media_dir in f.parents else f.name
                _import_item(
                    conn,
                    {
                        "path": rel,
                        "role": args.role,
                        "title": f.stem,
                        "mood": args.mood,
                        "genre": args.genre,
                        "tempo": args.tempo,
                    },
                    media_dir,
                )
                imported += 1
        else:
            ap.error("provide --manifest or --dir")
    finally:
        conn.close()
    print(json.dumps({"imported": imported}, indent=2))


if __name__ == "__main__":
    main()
