"""Import the Suno-rendered KOWL tracks (the repo-root ``suno/`` dump) into
``music_tracks``.

Filenames match the titles in ``docs/06-suno-prompts.md``; Suno gives two takes
per song (``Title.mp3`` + ``Title (1).mp3``) — both are imported (extra variety
for the random-tie-break matcher). Files are slugified and copied into
``MEDIA_DIR/music/imports/`` (served at ``/media``); rows are ``source='library'``.

Idempotent: a file already present (by destination path) is skipped.

Usage:  python scripts/import_suno.py [--src suno] [--force]
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# base title (Suno take-number " (N)" stripped) -> tags.
# Show beds (§C) carry the show's exact music_mood so the renderer's
# library-bed matcher (role='bed', mood LIKE %show.music_mood%) can find them.
I, V = True, False  # is_instrumental
META: dict[str, dict] = {
    # §A jingles / idents
    "The Owl Call":               dict(role="station_id", mood="eerie",              genre="a cappella ident",       tempo="slow", instr=V),
    "Ninety-Nine Point Three":    dict(role="station_id", mood="warm-but-uncanny",   genre="doo-wop",                tempo="slow", instr=V),
    "Fog Roll Bumper":            dict(role="bed",        mood="dreamy",             genre="dark ambient drone",     tempo="slow", instr=I),
    "Damn Fine":                  dict(role="jingle",     mood="nostalgic-uncanny",  genre="1950s diner jingle",     tempo="mid",  instr=V),
    "Lantern Road Sounder":       dict(role="stinger",    mood="industrial-nocturne",genre="dark ambient",           tempo="slow", instr=I),
    # §B Roadhouse Hour songs
    "Lantern Road":               dict(role="track", mood="dreamy",             genre="dream pop",              tempo="slow", instr=V),
    "Cherry Pie at Three":        dict(role="track", mood="melancholy",         genre="noir torch jazz",        tempo="slow", instr=V),
    "Black Lake":                 dict(role="track", mood="eerie",              genre="slow surf",              tempo="slow", instr=I),
    "If You're Still Awake":      dict(role="track", mood="tender",             genre="doo-wop ballad",         tempo="slow", instr=V),
    "Sawmill Lullaby":            dict(role="track", mood="slow-burning dread",  genre="dark ambient americana", tempo="slow", instr=V),
    "The Last Waltz in Glassfall":dict(role="track", mood="wistful",            genre="country waltz",          tempo="slow", instr=V),
    "Tremolo Heart":              dict(role="track", mood="nocturnal",          genre="1950s pop",              tempo="slow", instr=V),
    "Smoke in the Booth":         dict(role="track", mood="intimate",           genre="reverb torch",           tempo="slow", instr=V),
    "Cedar & Rain":               dict(role="track", mood="hypnotic",           genre="minimalist piano cello", tempo="slow", instr=I),
    "Roadhouse, 3 A.M.":          dict(role="track", mood="slow-burning dread",  genre="doom-jazz lounge",       tempo="slow", instr=I),
    "Dust on the Needle":         dict(role="track", mood="melancholy",         genre="slowcore ballad",        tempo="slow", instr=V),
    "Don't Drive Home Yet":       dict(role="track", mood="tender",             genre="dream pop",              tempo="mid",  instr=V),
    # §C show beds — mood == the show's music_mood (seed_demo) for bed matching
    "Bulletin Bed":               dict(role="bed", mood="tense ambient",              genre="ambient underscore", tempo="slow", instr=I),
    "After the Lights (bed)":     dict(role="bed", mood="dread-soaked twin-peaks jazz",genre="noir jazz",          tempo="slow", instr=I),
    "Fog Report (bed)":           dict(role="bed", mood="dreamy ambient drone",       genre="ambient drone",      tempo="slow", instr=I),
    "Damn Fine (under-score)":    dict(role="bed", mood="vintage AM diner jingle",    genre="vintage AM",         tempo="slow", instr=I),
}

_TAKE = re.compile(r"\s*\(\d+\)$")  # trailing Suno take number, e.g. " (1)"


def _base_title(stem: str) -> str:
    return _TAKE.sub("", stem).strip()


def _slug(stem: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")
    return s or "track"


def main() -> None:
    from app.config import settings
    from app.db import connect
    from app.init_db import init_db
    from app.services.ffmpeg_mix import probe_duration

    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(_REPO_ROOT / "suno"))
    ap.add_argument("--force", action="store_true", help="re-import even if path exists")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.is_dir():
        ap.error(f"source dir not found: {src}")

    init_db()
    media_dir = settings.media_dir
    dest_dir = media_dir / "music" / "imports"
    dest_dir.mkdir(parents=True, exist_ok=True)

    conn = connect()
    imported, skipped, unknown = 0, 0, []
    by_role: dict[str, int] = {}
    try:
        for f in sorted(src.glob("*.mp3")):
            base = _base_title(f.stem)
            meta = META.get(base)
            if meta is None:
                unknown.append(f.name)
                continue
            slug = _slug(f.stem)
            dest = dest_dir / f"{slug}.mp3"
            rel = f"music/imports/{slug}.mp3"
            exists = conn.execute(
                "SELECT id FROM music_tracks WHERE path=?", (rel,)
            ).fetchone()
            if exists and not args.force:
                skipped += 1
                continue
            if not dest.exists() or args.force:
                shutil.copy2(f, dest)
            duration = round(probe_duration(dest))
            if exists:
                conn.execute("DELETE FROM music_tracks WHERE id=?", (exists["id"],))
            conn.execute(
                "INSERT INTO music_tracks (source, role, title, mood, genre, tempo, "
                "is_instrumental, duration_sec, path, status, output_format) "
                "VALUES ('library', ?, ?, ?, ?, ?, ?, ?, ?, 'ready', 'mp3')",
                (
                    meta["role"], base, meta["mood"], meta["genre"], meta["tempo"],
                    1 if meta["instr"] else 0, duration, rel,
                ),
            )
            imported += 1
            by_role[meta["role"]] = by_role.get(meta["role"], 0) + 1
        conn.commit()
    finally:
        conn.close()

    print(f"imported={imported} skipped={skipped}")
    print("by role:", by_role)
    if unknown:
        print("UNKNOWN (no metadata, not imported):")
        for u in unknown:
            print("  -", u)


if __name__ == "__main__":
    main()
