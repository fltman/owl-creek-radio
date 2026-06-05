"""Writer-prompt assembly tests (llm.build_messages) — pure, no network.

Covers the phase-③ "grounding" additions:
  * the station ``setting`` (world bible) is injected into the system document so
    the host can name real Glassfall places instead of inventing them;
  * a song dedication's caller words (``dedication_note``) are woven into the
    Director's on-air directions, not just the bare name.
"""

from __future__ import annotations

from app.services import llm


def _ctx(**over):
    base = {
        "name": "Owl Creek Radio",
        "call_sign": "KOWL",
        "slogan": "the signal",
        "city": "Glassfall",
        "mood": "warm-but-uncanny",
        "era": "timeless late-night",
        "language": "en",
        "on_air_rules": "warmth first",
        "constraints": "no real brands",
    }
    base.update(over)
    return base


def _show():
    return {"name": "After the Lights Go Out", "type": "talk", "voices": [], "prompt": "host it"}


def test_station_document_injects_world_setting_when_present():
    setting = "the Blue Spruce diner, the black lake, Lantern Road, the 2:53 clocks."
    doc = llm._station_document(_ctx(setting=setting))
    assert "THE WORLD" in doc
    assert "Blue Spruce" in doc
    assert "Lantern Road" in doc
    # ordering: the world comes before the on-air rules so the host has it in hand.
    assert doc.index("THE WORLD") < doc.index("ON-AIR RULES")


def test_station_document_omits_world_block_when_setting_absent():
    doc = llm._station_document(_ctx())  # no setting key
    assert "THE WORLD" not in doc
    # the rest of the document is unaffected.
    assert "ON-AIR RULES" in doc and "Glassfall" in doc


def test_build_messages_carries_setting_into_system_prompt():
    msgs = llm.build_messages(
        _ctx(setting="the Blue Spruce, the black lake"),
        _show(),
        tips=[],
        memory_digest="",
    )
    assert msgs[0]["role"] == "system"
    assert "black lake" in msgs[0]["content"]


def test_intent_directions_weaves_dedication_note():
    directions = llm._intent_directions(
        {"shoutout": "Ruth", "dedication_note": "for her drive home past the lake"}
    )
    assert "SONG DEDICATION" in directions
    assert "Ruth" in directions
    assert "drive home past the lake" in directions


def test_intent_directions_dedication_without_note_is_bare_name():
    directions = llm._intent_directions({"shoutout": "Earl"})
    assert "SONG DEDICATION" in directions
    assert "Earl" in directions
    assert "They said" not in directions
