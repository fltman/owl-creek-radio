"""Voice & sonic texture (theme ④) — pure-function tests, no network.

  * per-show-type TTS stability so a steady ident and a breathy 3am whisper no
    longer render with identical delivery;
  * a caller's casual song description grounded in KOWL's signature sound before
    on-demand generation, so a fresh dedication matches the library's texture.
"""

from __future__ import annotations

from app.routers.song_requests import _KOWL_MUSIC_STYLE, _kowl_music_prompt
from app.services import renderer


def test_voice_stability_varies_by_show_type():
    # intimate/expressive registers sit low; the ceremonial ident sits high.
    assert renderer._voice_stability({"type": "talk"}) == 0.30
    assert renderer._voice_stability({"type": "weather"}) == 0.30
    assert renderer._voice_stability({"type": "station_id"}) == 0.50
    assert renderer._voice_stability({"type": "news"}) == 0.45
    # the late-night talk host is more expressive (lower) than the ident.
    assert (
        renderer._voice_stability({"type": "talk"})
        < renderer._voice_stability({"type": "station_id"})
    )


def test_voice_stability_defaults_for_unknown_or_missing():
    assert renderer._voice_stability({"type": "mystery"}) == renderer.DEFAULT_STABILITY
    assert renderer._voice_stability(None) == renderer.DEFAULT_STABILITY


def test_kowl_music_prompt_grounds_description_in_signature():
    p = _kowl_music_prompt("a slow dance for someone out past the lake")
    assert "a slow dance for someone out past the lake" in p
    assert _KOWL_MUSIC_STYLE in p
    # the fingerprint carries the library's texture words.
    assert "tape-saturated" in p.lower() or "reverb-drenched" in p.lower()


def test_kowl_music_prompt_has_a_default_when_description_empty():
    p = _kowl_music_prompt(None)
    assert _KOWL_MUSIC_STYLE in p
    assert "late-night" in p.lower()
