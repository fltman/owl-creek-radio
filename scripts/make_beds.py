"""Synthesize Owl Creek Radio's evergreen gap-fallback bed — NO API cost.

The station must never go silent. When the render buffer underruns, the player
loops a pre-rendered ambient bed (``MEDIA_DIR/<FALLBACK_BED_PATH>``) until a real
slot is ready. That bed is generated entirely with ffmpeg here — no LLM, no TTS,
no Music API — so gap-protection is always available and free.

Mood: Owl Creek's "Fog Roll" — eerie, dreamy, warm-but-uncanny. We layer:

  * a low sine drone at ~55 Hz (the room tone of the night),
  * a detuned ~82 Hz sine (a fifth-ish above, slow beating against the 55 Hz),
  * a third faint ~110 Hz octave shimmer,
  * gentle band-limited noise "wind" (filtered + tremolo'd) that breathes,
  * a slow whole-mix LFO tremolo so nothing sits perfectly still,

then ``afade`` in/out at the seam for a clean loop point, ``loudnorm`` to the
station's fallback target (``I=-18:TP=-1.5:LRA=11`` — a touch under the −16 LUFS
spoken segments so the bed sits *under* the next voice), 48 kHz stereo,
``libmp3lame -b:a 192k``.

Idempotent + standalone:

    python scripts/make_beds.py            # generate if missing
    python scripts/make_beds.py --force    # always regenerate
    python -m scripts.make_beds            # from backend/ on sys.path

It is also called on app startup (main.py lifespan) when the bed file is absent,
so the never-gap guarantee survives a fresh checkout.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# Make ``app`` importable whether run from the repo root or from backend/.
_REPO_ROOT = Path(__file__).resolve().parent.parent
_BACKEND = _REPO_ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

# Loudness / format targets (mirrors docs/04 §4.4 + ffmpeg_mix canon).
LOOP_SECONDS = 30
CANON_AR = 48000
CANON_AC = 2
FADE_SECONDS = 2.0
FALLBACK_I = -18.0
FALLBACK_TP = -1.5
FALLBACK_LRA = 11.0


def _ffmpeg_bin() -> str:
    """Resolve the ffmpeg binary from settings (falls back to PATH)."""
    try:
        from app.config import settings  # local import after sys.path tweak

        return settings.FFMPEG_PATH
    except Exception:  # noqa: BLE001 — script must run even without app config
        return "/opt/homebrew/bin/ffmpeg"


def _fallback_bed_abspath() -> Path:
    from app.config import settings

    return settings.fallback_bed_abspath


def _build_filter_complex(seconds: int) -> str:
    """The Fog Roll bed graph — layered drones + filtered-noise wind + LFOs.

    Three sine generators (lavfi) + one filtered noise source are mixed, given a
    slow whole-mix swell, faded in/out for a seamless loop seam, then resampled
    to canonical 48 kHz stereo. ``loudnorm`` is applied in the encode args (not
    here) so the measurement sees the faded, mixed signal.

    Slow movement uses ``apulsator`` (its ``hz`` accepts sub-Hz LFO rates, unlike
    ``tremolo`` whose ``f`` floors at 0.1 Hz) so the bed breathes on the long,
    eerie ~12-20s cycles the Fog Roll mood wants.
    """
    fade_out_start = max(0.0, seconds - FADE_SECONDS)
    return (
        # --- layer 1: the 55 Hz foundation drone, breathing on a slow LFO ---
        "[0:a]volume=0.40,apulsator=hz=0.07:amount=0.5[d55];"
        # --- layer 2: detuned ~82 Hz, beats slowly against the 55 Hz ---
        "[1:a]volume=0.26,apulsator=hz=0.05:amount=0.6[d82];"
        # --- layer 3: faint 110 Hz octave shimmer up top ---
        "[2:a]volume=0.12,apulsator=hz=0.09:amount=0.5[d110];"
        # --- layer 4: band-limited noise "wind" — highpass+lowpass + slow swell ---
        "[3:a]highpass=f=180,lowpass=f=1200,volume=0.05,"
        "apulsator=hz=0.10:amount=0.9[wind];"
        # --- mix the four layers (no auto-normalize: we control levels) ---
        "[d55][d82][d110][wind]amix=inputs=4:duration=longest:"
        "dropout_transition=0:normalize=0[bedraw];"
        # --- a gentle whole-mix swell so the seam never sits perfectly still ---
        "[bedraw]apulsator=hz=0.06:amount=0.35[bedlfo];"
        # --- clean loop seam: fade in at the head, out into the tail; then
        #     station fallback loudness target (a touch under spoken −16 LUFS) ---
        f"[bedlfo]afade=t=in:st=0:d={FADE_SECONDS},"
        f"afade=t=out:st={fade_out_start:.2f}:d={FADE_SECONDS},"
        f"loudnorm=I={FALLBACK_I}:TP={FALLBACK_TP}:LRA={FALLBACK_LRA},"
        f"aformat=channel_layouts=stereo,aresample={CANON_AR}[bed]"
    )


def make_fallback_bed(out_path: Path, seconds: int = LOOP_SECONDS, *, force: bool = False) -> Path:
    """Synthesize the eerie ambient loop at ``out_path`` (idempotent).

    Returns the path. If the file already exists and ``force`` is False, it is a
    no-op (the never-gap guarantee only needs the asset to *exist*).
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and not force:
        return out_path

    ffmpeg = _ffmpeg_bin()
    filt = _build_filter_complex(seconds)
    args = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        # four synthetic sources, each exactly ``seconds`` long
        "-f", "lavfi", "-t", str(seconds), "-i", "sine=frequency=55:sample_rate=48000",
        "-f", "lavfi", "-t", str(seconds), "-i", "sine=frequency=82:sample_rate=48000",
        "-f", "lavfi", "-t", str(seconds), "-i", "sine=frequency=110:sample_rate=48000",
        "-f", "lavfi", "-t", str(seconds), "-i", "anoisesrc=color=brown:sample_rate=48000:amplitude=0.6",
        "-filter_complex", filt,
        "-map", "[bed]",
        "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(out_path),
    ]
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0 or not out_path.exists():
        raise RuntimeError(
            f"ffmpeg failed to synthesize fallback bed ({proc.returncode}):\n"
            f"{proc.stderr[-2000:]}"
        )
    return out_path


def ensure_fallback_bed(force: bool = False) -> Path:
    """App-startup entry point: make sure the configured fallback bed exists.

    Reads the destination from settings (``MEDIA_DIR/<FALLBACK_BED_PATH>``) so it
    always matches what the player serves. Returns the absolute path.
    """
    out_path = _fallback_bed_abspath()
    return make_fallback_bed(out_path, force=force)


def _probe_duration(path: Path) -> float:
    ffmpeg = _ffmpeg_bin()
    ffprobe = str(Path(ffmpeg).with_name("ffprobe"))
    if not Path(ffprobe).exists():
        ffprobe = "ffprobe"
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        return float(proc.stdout.strip())
    except (ValueError, AttributeError):
        return 0.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthesize the Owl Creek fallback bed.")
    parser.add_argument("--force", action="store_true", help="regenerate even if it exists")
    parser.add_argument("--seconds", type=int, default=LOOP_SECONDS, help="loop length (default 30)")
    args = parser.parse_args()

    out_path = _fallback_bed_abspath()
    make_fallback_bed(out_path, seconds=args.seconds, force=args.force)
    dur = _probe_duration(out_path)
    print(f"fallback bed: {out_path}")
    print(f"duration: {dur:.2f}s  ({'OK' if dur > 0 else 'EMPTY — FAILED'})")
    return 0 if dur > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
