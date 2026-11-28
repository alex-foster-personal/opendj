"""Tests for :mod:`apps.webui.server.midi_catalog_actions`, catalog rows to MIDI actions."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter

from apps.webui.server.midi_catalog_actions import ACTION_TABLE, translate_control
from apps.webui.server.routes.midi_maps import MidiActionModel

_ACTION = TypeAdapter(MidiActionModel)


@pytest.mark.parametrize("entry", ACTION_TABLE, ids=lambda entry: entry.example)
def test_every_table_row_yields_a_valid_action(entry) -> None:
    """[if] an ACTION_TABLE row is applied to its sample control for deck 1 [then] the action validates against the midi_maps action models, [else stop]."""
    section = sorted(entry.sections)[0]
    action = translate_control({"name": entry.example, "section": section}, 1)
    assert action is not None, f"{entry.example} in {section} did not translate"
    assert action["type"] == entry.template["type"], "the sample must hit its own row"
    _ACTION.validate_python(action)


def test_play_pause_and_crossfader_translate_exactly() -> None:
    """[if] play_pause in deck is translated for deck 2 and crossfader in mixer [then] they give deck_play_toggle deck 2 and mixer_global crossfader, [else stop]."""
    assert translate_control({"name": "play_pause", "section": "deck"}, 2) == {"type": "deck_play_toggle", "deck": 2}
    assert translate_control({"name": "crossfader", "section": "mixer"}, 1) == {
        "type": "mixer_global",
        "target": "crossfader",
    }


@pytest.mark.parametrize("name", ["channel1_input", "hotcue_1_clear", "lfo_depth"])
def test_an_unknown_name_is_not_guessed(name: str) -> None:
    """[if] a row's name matches no table row, such as channel1_input [then] translate_control returns None, [else stop]."""
    assert translate_control({"name": name, "section": "deck"}, 1) is None


def test_hot_cue_number_becomes_its_slot_letter() -> None:
    """[if] hotcue_3_activate is translated [then] its slot is C, [else stop]."""
    assert translate_control({"name": "hotcue_3_activate_2", "section": "deck"}, 1) == {
        "type": "deck_hot_cue",
        "deck": 1,
        "slot": "C",
    }
