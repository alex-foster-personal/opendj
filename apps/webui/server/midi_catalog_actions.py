"""Deck-diagrams catalog control rows to installed-map MIDI actions (#10089).

The deck-diagrams catalog names each control the way its source mapping did
(`play`, `cue_default`, `hotcue_3_activate`, `filter_high`, `crossfader`, ...) and
files it under a section (`deck`, `mixer`, `browser`, `other`). A repeated control
carries an instance suffix (`play_2`), which is NOT a deck number: the caller
says which deck the row belongs to.

``ACTION_TABLE`` is data: one row per action, each a section set, a full-match
name pattern and an action template. In a template, ``"$deck"`` becomes the deck
and ``"$slot"`` the hot-cue letter for the pattern's first group. A name that no
row matches is not translated: ``translate_control`` returns None rather than
guess, so a draft map leaves that control unbound.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

HOT_CUE_SLOTS = "ABCDEFGH"
# An instance counter some catalog rows carry (`play_2`); not a deck.
_INSTANCE_SUFFIX = r"(?:_\d+)?"


@dataclass(frozen=True)
class CatalogAction:
    """One translation: rows in ``sections`` whose name fully matches ``pattern``."""

    sections: frozenset[str]
    pattern: str
    template: Mapping[str, Any]
    #: A catalog name this row translates, so every row can be tested.
    example: str


def _row(sections: str, names: str, template: Mapping[str, Any], example: str) -> CatalogAction:
    return CatalogAction(frozenset(sections.split()), rf"(?:{names}){_INSTANCE_SUFFIX}", template, example)


DECK = "deck"
MIXER = "mixer"
BROWSE = "browser other library"
ANY = "deck mixer browser other library"

ACTION_TABLE: tuple[CatalogAction, ...] = (
    _row(DECK, r"play|play_pause", {"type": "deck_play_toggle", "deck": "$deck"}, "play_pause"),
    _row(DECK, r"cue|cue_default", {"type": "deck_cue", "deck": "$deck"}, "cue_default"),
    _row(DECK, r"sync|beatsync|sync_enabled", {"type": "deck_sync_toggle", "deck": "$deck"}, "beatsync"),
    _row(
        DECK,
        r"hotcue_([1-8])(?:_activate)?",
        {"type": "deck_hot_cue", "deck": "$deck", "slot": "$slot"},
        "hotcue_3_activate",
    ),
    _row(
        DECK,
        r"auto_loop|autoloop|beatloop_activate",
        {"type": "deck_auto_loop_toggle", "deck": "$deck"},
        "beatloop_activate",
    ),
    _row(
        DECK,
        r"beatloop_4_activate|beat_loop_4",
        {"type": "deck_beat_loop", "deck": "$deck", "beats": 4},
        "beatloop_4_activate",
    ),
    _row(DECK, r"reloop_exit|loop_exit", {"type": "deck_loop_exit", "deck": "$deck"}, "reloop_exit"),
    _row(DECK, r"rate|pitch", {"type": "deck_pitch", "deck": "$deck", "lsbOffset": None}, "rate"),
    _row(DECK, r"jog|jog_wheel|wheel_turn", {"type": "deck_jog", "deck": "$deck"}, "jog_wheel"),
    _row(DECK, r"pregain|trim", {"type": "mixer_channel", "deck": "$deck", "target": "trim"}, "pregain"),
    _row(
        DECK,
        r"filter_high|eq_high",
        {"type": "mixer_channel", "deck": "$deck", "target": "eq", "band": "high"},
        "filter_high",
    ),
    _row(
        DECK,
        r"filter_mid|eq_mid",
        {"type": "mixer_channel", "deck": "$deck", "target": "eq", "band": "mid"},
        "filter_mid",
    ),
    _row(
        DECK,
        r"filter_low|eq_low",
        {"type": "mixer_channel", "deck": "$deck", "target": "eq", "band": "low"},
        "filter_low",
    ),
    _row(DECK, r"filter|quick_effect", {"type": "mixer_channel", "deck": "$deck", "target": "filter"}, "quick_effect"),
    _row(DECK, r"volume|fader|channel_fader", {"type": "mixer_channel", "deck": "$deck", "target": "fader"}, "volume"),
    _row(DECK, r"pfl|channel_cue|headphone_cue", {"type": "channel_cue", "deck": "$deck"}, "pfl"),
    _row(MIXER, r"crossfader", {"type": "mixer_global", "target": "crossfader"}, "crossfader"),
    _row(MIXER, r"master|master_volume|main_volume", {"type": "mixer_global", "target": "master"}, "master_volume"),
    _row(MIXER, r"head_mix|headphone_mix|cue_mix", {"type": "headphone_mix"}, "head_mix"),
    _row(MIXER, r"head_volume|head_gain|headphone_level|headphone_volume", {"type": "headphone_level"}, "head_volume"),
    _row(BROWSE, r"select_track_knob|browse|browse_rotate", {"type": "browse_encoder"}, "select_track_knob"),
    _row(DECK, r"load|load_selected_track", {"type": "browse_load", "deck": "$deck"}, "load_selected_track"),
    _row(ANY, r"shift", {"type": "shift_modifier"}, "shift"),
)


def _fill(template: Mapping[str, Any], deck: int, match: re.Match[str]) -> dict[str, Any]:
    action: dict[str, Any] = {}
    for key, value in template.items():
        if value == "$deck":
            value = deck
        elif value == "$slot":
            value = HOT_CUE_SLOTS[int(match.group(1)) - 1]
        action[key] = value
    return action


def translate_control(row: Mapping[str, Any], deck: int) -> dict[str, Any] | None:
    """The action for one catalog control row on ``deck``, or None when no row matches."""
    name = row.get("name")
    section = row.get("section")
    if not isinstance(name, str) or not isinstance(section, str):
        return None
    for entry in ACTION_TABLE:
        if section not in entry.sections:
            continue
        match = re.fullmatch(entry.pattern, name)
        if match is not None:
            return _fill(entry.template, deck, match)
    return None
