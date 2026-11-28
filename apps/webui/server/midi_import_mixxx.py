"""Clean-room reader for a Mixxx XML controller mapping the user supplies.

The format is described publicly on the Mixxx wiki page 'Midi Controller
Mapping File Format': ``<MixxxControllerPreset>`` holding ``<info>`` and one
``<controller>`` with ``<controls>`` (``<control>`` rows of ``<group>``,
``<key>``, ``<status>``, ``<midino>``, ``<options>``) and ``<outputs>``
(``<output>`` rows that add ``<on>`` and ``<off>``). Mixxx mapping files are
GPL-2.0: this module reads a file at runtime and never bundles one.

The result is plain data in the installed-map wire shape (see
routes/midi_maps.py); the route validates it. Nothing is invented: a control
whose key is not in the tables below, or that a script handles, becomes a
``hints`` entry, and ``<scriptfiles>`` JavaScript is never run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as DefusedET  # type: ignore[import-untyped]

# [ChannelN] keys -> action, deck filled from N.
CHANNEL_KEYS: dict[str, dict[str, Any]] = {
    "play": {"type": "deck_play_toggle"},
    "cue_default": {"type": "deck_cue"},
    "sync_enabled": {"type": "deck_sync_toggle"},
    "reloop_exit": {"type": "deck_loop_exit"},
    "rate": {"type": "deck_pitch", "lsbOffset": None},
    "volume": {"type": "mixer_channel", "target": "fader"},
    "pregain": {"type": "mixer_channel", "target": "trim"},
    "filterHigh": {"type": "mixer_channel", "target": "eq", "band": "high"},
    "filterMid": {"type": "mixer_channel", "target": "eq", "band": "mid"},
    "filterLow": {"type": "mixer_channel", "target": "eq", "band": "low"},
    "pfl": {"type": "channel_cue"},
    "LoadSelectedTrack": {"type": "browse_load"},
}

# Keys outside a channel group, by (group, key).
GLOBAL_KEYS: dict[tuple[str, str], dict[str, Any]] = {
    ("[Master]", "crossfader"): {"type": "mixer_global", "target": "crossfader"},
    ("[Master]", "volume"): {"type": "mixer_global", "target": "master"},
    ("[Master]", "headMix"): {"type": "headphone_mix"},
    ("[Master]", "headVolume"): {"type": "headphone_level"},
    ("[Library]", "MoveVertical"): {"type": "browse_encoder"},
}

# [ChannelN] output keys -> runtime LedTrigger, deck filled from N.
# cue_indicator has no LedTrigger in midi-types.ts, so it is counted as ignored.
CHANNEL_LEDS: dict[str, dict[str, Any]] = {
    "play_indicator": {"kind": "deck_playing"},
    "sync_enabled": {"kind": "beat_sync_enabled"},
    "pfl": {"kind": "channel_cue_enabled"},
    "loop_enabled": {"kind": "loop_engaged"},
}

HOT_CUE_SLOTS = "ABCDEFGH"

_CHANNEL = re.compile(r"^\[Channel([1-4])\]$")
_HOTCUE_ACTIVATE = re.compile(r"^hotcue_([1-8])_activate$")
_HOTCUE_ENABLED = re.compile(r"^hotcue_([1-8])_enabled$")
_BEATLOOP_ACTIVATE = re.compile(r"^beatloop_(\d+(?:\.\d+)?)_activate$")

# Mixxx's documented defaults when an <output> row omits <on> / <off>.
_DEFAULT_ON = 0x7F
_DEFAULT_OFF = 0x00


class MixxxImportError(ValueError):
    """The file is not a readable Mixxx controller mapping."""


@dataclass
class MixxxImport:
    model: str
    # (group, key, binding): the label lets the route turn a binding the
    # installer refuses into a hint.
    bindings: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    leds: list[dict[str, Any]] = field(default_factory=list)
    hints: list[dict[str, str]] = field(default_factory=list)
    ignored_outputs: int = 0


def channel_deck(group: str) -> int | None:
    match = _CHANNEL.match(group)
    return int(match.group(1)) if match else None


def control_action(group: str, key: str) -> dict[str, Any] | None:
    """The installed-map action for one Mixxx (group, key), or None."""
    deck = channel_deck(group)
    if deck is None:
        found = GLOBAL_KEYS.get((group, key))
        return dict(found) if found is not None else None
    if key in CHANNEL_KEYS:
        return {**CHANNEL_KEYS[key], "deck": deck}
    if match := _HOTCUE_ACTIVATE.match(key):
        return {"type": "deck_hot_cue", "deck": deck, "slot": HOT_CUE_SLOTS[int(match.group(1)) - 1]}
    if match := _BEATLOOP_ACTIVATE.match(key):
        return {"type": "deck_beat_loop", "deck": deck, "beats": float(match.group(1))}
    return None


def output_trigger(group: str, key: str) -> dict[str, Any] | None:
    """The runtime LedTrigger for one Mixxx output (group, key), or None."""
    deck = channel_deck(group)
    if deck is None:
        return None
    if key in CHANNEL_LEDS:
        return {**CHANNEL_LEDS[key], "deck": deck}
    if match := _HOTCUE_ENABLED.match(key):
        return {"kind": "hot_cue_present", "deck": deck, "slot": HOT_CUE_SLOTS[int(match.group(1)) - 1]}
    return None


def _byte(text: str | None, what: str) -> int:
    raw = (text or "").strip()
    try:
        value = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
    except ValueError as exc:
        raise MixxxImportError(f"{what} {raw!r} is not a number") from exc
    if not 0 <= value <= 0xFF:
        raise MixxxImportError(f"{what} {raw!r} is not a byte")
    return value


def midi_source(status: int, midino: int) -> dict[str, Any] | None:
    """A status byte and data1 as an installed-map source, or None when the
    message type has no binding kind (aftertouch, program change...)."""
    kinds = {0x8: "note", 0x9: "note", 0xB: "cc", 0xE: "pitchbend"}
    kind = kinds.get(status >> 4)
    if kind is None:
        return None
    return {"ch": (status & 0x0F) + 1, "kind": kind, "id": 0 if kind == "pitchbend" else midino}


def _text(row: Element, tag: str) -> str:
    return (row.findtext(tag) or "").strip()


def _hint(group: str, key: str, reason: str) -> dict[str, str]:
    return {"group": group, "key": key, "reason": reason}


def _led_rule(row: Element, file_name: str) -> dict[str, Any] | None:
    """One <output> row as a leds rule, or None when no LedTrigger matches."""
    group, key = _text(row, "group"), _text(row, "key")
    trigger = output_trigger(group, key)
    status = _byte(row.findtext("status"), "status")
    if trigger is None or status >> 4 != 0x9:
        return None
    on, off = row.findtext("on"), row.findtext("off")
    return {
        "trigger": trigger,
        "out": {
            "ch": (status & 0x0F) + 1,
            "note": _byte(row.findtext("midino"), "midino"),
            "velocityOn": _DEFAULT_ON if on is None else _byte(on, "on"),
            "velocityOff": _DEFAULT_OFF if off is None else _byte(off, "off"),
        },
        "provenance": {"tier": "mixxx", "cite": f"{file_name}: {group} {key}", "verified": False},
    }


def _preset(xml: bytes) -> tuple[Element, Element]:
    """The <MixxxControllerPreset> root and its <controller>."""
    try:
        root = DefusedET.fromstring(xml)
    except (
        DefusedET.ParseError,
        DefusedET.DTDForbidden,
        DefusedET.EntitiesForbidden,
        DefusedET.ExternalReferenceForbidden,
    ) as exc:
        raise MixxxImportError(f"not well-formed XML: {exc}") from exc
    if root.tag != "MixxxControllerPreset":
        raise MixxxImportError(f"root element is <{root.tag}>, not <MixxxControllerPreset>")
    controller = root.find("controller")
    if controller is None:
        raise MixxxImportError("no <controller> element")
    return root, controller


def parse_mixxx(xml: bytes, *, file_name: str) -> MixxxImport:
    """Translate one Mixxx mapping file; raises MixxxImportError when unreadable."""
    root, controller = _preset(xml)
    result = MixxxImport(model=_text(root, "info/name") or controller.get("id") or file_name)
    seen: dict[tuple[int, str, int], dict[str, Any]] = {}
    for row in controller.iterfind("controls/control"):
        group, key = _text(row, "group"), _text(row, "key")
        options = {child.tag.lower() for child in row.iterfind("options/*")}
        if "script-binding" in options or "." in key:
            result.hints.append(_hint(group, key, "handled by a script function"))
            continue
        action = control_action(group, key)
        if action is None:
            result.hints.append(_hint(group, key, "no Open DJ action for this key"))
            continue
        source = midi_source(_byte(row.findtext("status"), "status"), _byte(row.findtext("midino"), "midino"))
        if source is None:
            result.hints.append(_hint(group, key, "unsupported MIDI message type"))
            continue
        slot = (source["ch"], source["kind"], source["id"])
        if slot in seen:
            # The note-off twin of a note-on row is the same binding.
            if seen[slot]["action"] != action:
                result.hints.append(_hint(group, key, "source already bound by an earlier control"))
            continue
        binding: dict[str, Any] = {
            "source": source,
            "action": action,
            "invert": "invert" in options,
            "relative": "selectknob" in options,
            "provenance": {"tier": "mixxx", "cite": f"{file_name}: {group} {key}", "verified": False},
        }
        if source["kind"] == "cc" and "button" in options:
            binding["ccButton"] = True
        seen[slot] = binding
        result.bindings.append((group, key, binding))

    for row in controller.iterfind("outputs/output"):
        rule = _led_rule(row, file_name)
        if rule is None:
            result.ignored_outputs += 1
        else:
            result.leds.append(rule)
    return result
