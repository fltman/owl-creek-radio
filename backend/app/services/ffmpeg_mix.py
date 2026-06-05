"""ffmpeg mixing — the VERIFIED commands from docs/04.

Two paths:

* **Talk-only (no music bed)** — concat the per-utterance WAVs into one
  voiceover track, then two-pass ``loudnorm I=-16:TP=-1.5:LRA=11`` to a final
  ``libmp3lame -b:a 192k`` MP3. This is the phase-1 path and requires NO paid
  Music API call.
* **Bed present** — sidechain-duck the looping bed under the voiceover, prepend
  the jingle as a cold open, concat, two-pass loudnorm. (docs/04 §4.2–4.3)

All intermediates are 48 kHz / stereo / s16le; the final encode is MP3 192k.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Optional

from ..config import settings

CANON_AR = 48000
CANON_AC = 2
LOUDNORM_I = -16.0
LOUDNORM_TP = -1.5
LOUDNORM_LRA = 11.0


class FFmpegError(RuntimeError):
    pass


def _run(args: list[str], capture: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if proc.returncode != 0 and not capture:
        raise FFmpegError(
            f"ffmpeg failed ({proc.returncode}): {' '.join(args)}\n{proc.stderr[-2000:]}"
        )
    return proc


def ffmpeg_bin() -> str:
    return settings.FFMPEG_PATH


def ffprobe_bin() -> str:
    """Assume ffprobe sits next to ffmpeg (homebrew install)."""
    p = Path(settings.FFMPEG_PATH)
    cand = p.with_name("ffprobe")
    return str(cand) if cand.exists() else "ffprobe"


def probe_duration(path: Path | str) -> float:
    """Return media duration in seconds via ffprobe (0.0 on failure)."""
    proc = subprocess.run(
        [
            ffprobe_bin(),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        return float(proc.stdout.strip())
    except (ValueError, AttributeError):
        return 0.0


# ---------------------------------------------------------------------------
# Voiceover concat (stage 2)
# ---------------------------------------------------------------------------


def concat_voiceover(wavs: list[Path], out_path: Path, pad_dur: float = 0.25) -> Path:
    """Resample each utterance to canonical format + small gap, concat → one WAV.

    Mirrors docs/04 §Stage 2 but generalized to N inputs.
    """
    if not wavs:
        raise FFmpegError("concat_voiceover: no input WAVs")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if len(wavs) == 1:
        # Single utterance: just normalize format (still pad a touch of tail).
        args = [
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(wavs[0]),
            "-af", f"aresample={CANON_AR},aformat=channel_layouts=stereo,apad=pad_dur={pad_dur}",
            "-ar", str(CANON_AR), "-ac", str(CANON_AC), "-c:a", "pcm_s16le",
            str(out_path),
        ]
        _run(args)
        return out_path

    inputs: list[str] = []
    for w in wavs:
        inputs += ["-i", str(w)]
    filt_parts = []
    for i in range(len(wavs)):
        filt_parts.append(
            f"[{i}:a]aresample={CANON_AR},aformat=channel_layouts=stereo,"
            f"apad=pad_dur={pad_dur}[a{i}]"
        )
    labels = "".join(f"[a{i}]" for i in range(len(wavs)))
    filt = (
        ";".join(filt_parts)
        + f";{labels}concat=n={len(wavs)}:v=0:a=1[vo]"
    )
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        *inputs,
        "-filter_complex", filt,
        "-map", "[vo]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "pcm_s16le", str(out_path),
    ]
    _run(args)
    return out_path


# ---------------------------------------------------------------------------
# Loudnorm two-pass (stage 4.3) — shared by both paths
# ---------------------------------------------------------------------------


_LOUDNORM_KEYS = (
    "input_i",
    "input_tp",
    "input_lra",
    "input_thresh",
    "target_offset",
)


def _measure_loudnorm(in_wav: Path) -> Optional[dict]:
    """Pass 1: measure loudness, parse the JSON ffmpeg prints to stderr."""
    args = [
        ffmpeg_bin(), "-hide_banner", "-i", str(in_wav),
        "-af",
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}:print_format=json",
        "-f", "null", "-",
    ]
    proc = _run(args, capture=True)
    stderr = proc.stderr
    # The JSON block is the last {...} in stderr.
    match = re.search(r"\{[^{}]*\}\s*$", stderr.strip(), re.DOTALL)
    if not match:
        # try any json-looking block
        match = re.search(r"\{.*\}", stderr, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not all(k in data for k in _LOUDNORM_KEYS):
        return None
    return data


def _loudnorm_apply_filter(measured: Optional[dict]) -> str:
    base = f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}"
    if not measured:
        # one-pass fallback
        return f"{base}:linear=true"
    return (
        f"{base}:"
        f"measured_I={measured['input_i']}:"
        f"measured_TP={measured['input_tp']}:"
        f"measured_LRA={measured['input_lra']}:"
        f"measured_thresh={measured['input_thresh']}:"
        f"offset={measured['target_offset']}:"
        f"linear=true:print_format=summary"
    )


def loudnorm_to_mp3(in_wav: Path, out_mp3: Path) -> Path:
    """Two-pass EBU R128 loudnorm → final libmp3lame 192k MP3."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    measured = _measure_loudnorm(in_wav)
    af = _loudnorm_apply_filter(measured)
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(in_wav),
        "-af", af,
        "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(out_mp3),
    ]
    _run(args)
    return out_mp3


# ---------------------------------------------------------------------------
# Talk-only path (NO music bed) — phase 1
# ---------------------------------------------------------------------------


def mix_voice_only(voiceover_wav: Path, out_mp3: Path) -> Path:
    """Voice-only segment: just two-pass loudnorm the concatenated VO → MP3."""
    return loudnorm_to_mp3(voiceover_wav, out_mp3)


# ---------------------------------------------------------------------------
# Bed path (jingle + ducked bed + VO) — docs/04 §4.2
# ---------------------------------------------------------------------------


def mix_with_bed(
    voiceover_wav: Path,
    bed_wav: Path,
    out_mp3: Path,
    jingle_wav: Optional[Path] = None,
    work_dir: Optional[Path] = None,
) -> Path:
    """Full single-pass assembly (docs/04 §4.2) then two-pass loudnorm → MP3."""
    work_dir = work_dir or out_mp3.parent
    work_dir.mkdir(parents=True, exist_ok=True)
    segment_wav = work_dir / "segment.wav"

    vo_dur = probe_duration(voiceover_wav)
    body_len = max(vo_dur + 1.0, 2.0)  # VO + lead-in + tail

    if jingle_wav and jingle_wav.exists():
        filt = (
            "[2:a]adelay=500|500,apad[vo];"
            "[vo]asplit[vo_mix][vo_key];"
            f"[1:a]aloop=loop=-1:size=2e9,atrim=0:{body_len:.2f},volume=0.4[bedlong];"
            "[bedlong][vo_key]sidechaincompress="
            "threshold=0.05:ratio=8:attack=15:release=350[bedduck];"
            "[bedduck][vo_mix]amix=inputs=2:duration=first:"
            "dropout_transition=0:normalize=0[body];"
            "[0:a]volume=0.9[jin];"
            "[jin][body]concat=n=2:v=0:a=1[seg];"
            f"[seg]aformat=channel_layouts=stereo,aresample={CANON_AR}[out]"
        )
        args = [
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(jingle_wav), "-i", str(bed_wav), "-i", str(voiceover_wav),
            "-filter_complex", filt,
            "-map", "[out]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
            "-c:a", "pcm_s16le", str(segment_wav),
        ]
    else:
        # No jingle: duck the looping bed under the VO, no cold-open.
        filt = (
            "[1:a]apad[vo];"
            "[vo]asplit[vo_mix][vo_key];"
            f"[0:a]aloop=loop=-1:size=2e9,atrim=0:{body_len:.2f},volume=0.35[bedlong];"
            "[bedlong][vo_key]sidechaincompress="
            "threshold=0.05:ratio=8:attack=20:release=400[bedduck];"
            "[bedduck][vo_mix]amix=inputs=2:duration=first:"
            f"dropout_transition=0:normalize=0[seg];"
            f"[seg]aformat=channel_layouts=stereo,aresample={CANON_AR}[out]"
        )
        args = [
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(bed_wav), "-i", str(voiceover_wav),
            "-filter_complex", filt,
            "-map", "[out]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
            "-c:a", "pcm_s16le", str(segment_wav),
        ]
    _run(args)
    return loudnorm_to_mp3(segment_wav, out_mp3)


# ---------------------------------------------------------------------------
# Track-backed music segment (DJ intro + library song) — phase 4
# ---------------------------------------------------------------------------


def _normalize_to_canon_wav(in_path: Path, out_wav: Path) -> Path:
    """Loudnorm one input to the station target (-16 LUFS) → canonical WAV.

    Single-pass linear loudnorm (the body is short enough that the two-pass cost
    isn't worth it per-input; the FINAL concatenated segment gets the verified
    two-pass treatment). Resampled to 48 kHz / stereo so the concat graph never
    negotiates format — same canonical-intermediate discipline as the rest.
    """
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    af = (
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}:linear=true,"
        f"aformat=channel_layouts=stereo,aresample={CANON_AR}"
    )
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(in_path),
        "-af", af,
        "-ar", str(CANON_AR), "-ac", str(CANON_AC), "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    _run(args)
    return out_wav


def mix_track_segment(
    track_file: Path,
    out_mp3: Path,
    intro_wav: Optional[Path] = None,
    work_dir: Optional[Path] = None,
) -> Path:
    """The Roadhouse Hour music segment: [DJ intro] then the [library track].

    Each input area is loudnorm'd to the -16 LUFS station target so the song sits
    LEVEL with the talk (docs/04 §Stage 4 "one loudness target station-wide"),
    then concatenated into one segment and given the verified two-pass R128 pass
    so the final MP3 matches every other slot. ``intro_wav`` is the spoken
    back-announce/intro; when omitted (rare) the track airs on its own.

    This path performs NO paid API calls — it only mixes files already on disk
    (a library track + a TTS/placeholder intro the caller produced).
    """
    work_dir = work_dir or out_mp3.parent
    work_dir.mkdir(parents=True, exist_ok=True)
    segment_wav = work_dir / "music_segment.wav"

    track_norm = _normalize_to_canon_wav(track_file, work_dir / "track_norm.wav")

    if intro_wav and Path(intro_wav).exists():
        intro_norm = _normalize_to_canon_wav(intro_wav, work_dir / "intro_norm.wav")
        # concat the (already canonical) intro then the track.
        filt = (
            "[0:a]apad=pad_dur=0.35[intro];"
            "[intro][1:a]concat=n=2:v=0:a=1[seg]"
        )
        args = [
            ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(intro_norm), "-i", str(track_norm),
            "-filter_complex", filt,
            "-map", "[seg]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
            "-c:a", "pcm_s16le", str(segment_wav),
        ]
        _run(args)
    else:
        segment_wav = track_norm

    return loudnorm_to_mp3(segment_wav, out_mp3)


# ---------------------------------------------------------------------------
# Dry-run placeholder segment (zero-cost live-loop testing)
# ---------------------------------------------------------------------------


def synthesize_placeholder(out_mp3: Path, seconds: float) -> Path:
    """Synthesize a quiet ambient placeholder of ``seconds`` → final MP3.

    Used by RENDER_DRY_RUN: a soft low sine + faint filtered noise bed, faded
    in/out and loudnorm'd to the station's spoken target so it slots into the
    queue exactly like a real segment (same format, same loudness, same encode).
    NO LLM/TTS/Music API is touched.
    """
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    dur = max(1.0, float(seconds))
    fade = min(0.75, dur / 4.0)
    fade_out_start = max(0.0, dur - fade)
    filt = (
        # low sine 'tone' + faint brown-noise wash, mixed and gently moving
        "[0:a]volume=0.18[tone];"
        "[1:a]highpass=f=200,lowpass=f=2000,volume=0.04[hiss];"
        "[tone][hiss]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[bed];"
        f"[bed]afade=t=in:st=0:d={fade:.2f},afade=t=out:st={fade_out_start:.2f}:d={fade:.2f},"
        f"loudnorm=I={LOUDNORM_I}:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA},"
        f"aformat=channel_layouts=stereo,aresample={CANON_AR}[out]"
    )
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-t", f"{dur:.2f}", "-i", f"sine=frequency=110:sample_rate={CANON_AR}",
        "-f", "lavfi", "-t", f"{dur:.2f}",
        "-i", f"anoisesrc=color=brown:sample_rate={CANON_AR}:amplitude=0.5",
        "-filter_complex", filt,
        "-map", "[out]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(out_mp3),
    ]
    _run(args)
    return out_mp3


def synthesize_placeholder_wav(out_wav: Path, seconds: float) -> Path:
    """Synthesize a short canonical-WAV placeholder (no loudnorm/encode).

    The RENDER_DRY_RUN counterpart of a TTS DJ intro: a brief soft tone the
    track-backed music path can concat in front of a real library song WITHOUT
    any LLM/TTS call. Output is the canonical 48 kHz/stereo/s16le intermediate so
    ``mix_track_segment`` ingests it directly.
    """
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.5, float(seconds))
    fade = min(0.4, dur / 4.0)
    fade_out_start = max(0.0, dur - fade)
    filt = (
        f"[0:a]volume=0.18,afade=t=in:st=0:d={fade:.2f},"
        f"afade=t=out:st={fade_out_start:.2f}:d={fade:.2f},"
        f"aformat=channel_layouts=stereo,aresample={CANON_AR}[out]"
    )
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-t", f"{dur:.2f}",
        "-i", f"sine=frequency=146:sample_rate={CANON_AR}",
        "-filter_complex", filt,
        "-map", "[out]", "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "pcm_s16le", str(out_wav),
    ]
    _run(args)
    return out_wav


# ---------------------------------------------------------------------------
# Gap-fallback bed (docs/04 §4.4)
# ---------------------------------------------------------------------------


def make_fallback_bed(source_bed: Path, out_mp3: Path, seconds: int = 20) -> Path:
    """Loop ``source_bed`` to ``seconds`` with fade in/out + quieter loudnorm."""
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    args = [
        ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
        "-stream_loop", "-1", "-i", str(source_bed), "-t", str(seconds),
        "-af",
        f"afade=t=in:st=0:d=1,afade=t=out:st={seconds-1}:d=1,"
        f"loudnorm=I=-18:TP={LOUDNORM_TP}:LRA={LOUDNORM_LRA}",
        "-ar", str(CANON_AR), "-ac", str(CANON_AC),
        "-c:a", "libmp3lame", "-b:a", "192k",
        str(out_mp3),
    ]
    _run(args)
    return out_mp3
