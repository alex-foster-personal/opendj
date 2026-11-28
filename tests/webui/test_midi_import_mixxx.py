"""Mixxx XML mapping import (#10099): POST /api/v1/midi/maps/import?format=mixxx.

The fixture is a minimal file written for this repo from the public format
description, one row per supported key, plus rows that must become hints or
be ignored.

Regression lines:
  if a Mixxx file installs without returning the installed document then broken
  if a file that is not a MixxxControllerPreset gets anything but MIDI_IMPORT_UNREADABLE then broken
  if a translation table row maps to the wrong action then broken
  if an unknown or script-handled control is dropped instead of hinted then broken
  if a LedTrigger output is not a leds rule, or a non-LED output is not counted, then broken
  if an imported binding is not tier mixxx and unverified then broken
  if the imported document does not round-trip through PUT unchanged then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend
from apps.webui.server.midi_import_mixxx import (
    CHANNEL_KEYS,
    CHANNEL_LEDS,
    GLOBAL_KEYS,
    control_action,
    midi_source,
    output_trigger,
)

# requirement: CTRL-15447

FIXTURE = Path(__file__).parent / "fixtures" / "midi" / "mixxx-minimal.midi.xml"
URL = "/api/v1/midi/maps/import?format=mixxx&id=user-tc1&nameMatch=TC-1"


@pytest.fixture
def midi_client(tmp_path: Path) -> Iterator[TestClient]:
    """App with an isolated data dir so installed maps land under tmp_path."""
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    app = create_app(
        backend=InMemoryBackend(),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        yield client


def _import(client: TestClient) -> dict[str, Any]:
    r = client.post(URL, content=FIXTURE.read_bytes(), headers={"content-type": "application/xml"})
    assert r.status_code == 200, r.text
    return r.json()


def _bound(doc: dict[str, Any], key: str) -> dict[str, Any]:
    return next(b for b in doc["bindings"] if b["provenance"]["cite"].endswith(f" {key}"))


def test_import_installs_and_returns_the_map(midi_client: TestClient) -> None:
    """The response carries the installed MidiMapDoc, and GET reads the same document."""
    out = _import(midi_client)
    assert out["map"]["id"] == "user-tc1"
    assert out["map"]["nameMatch"] == "TC-1"
    assert out["map"]["model"] == "Test Controller TC-1"
    assert midi_client.get("/api/v1/midi/maps/user-tc1").json() == out["map"]


@pytest.mark.parametrize(
    "body",
    [b"<not-closed", b"<?xml version='1.0'?><MixxxControllerPreset/>", b"<Other><controller/></Other>"],
)
def test_unreadable_file_is_refused(midi_client: TestClient, body: bytes) -> None:
    """Malformed XML, a preset with no controller, or another root: 422 with the parser's reason."""
    r = midi_client.post(URL, content=body)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "MIDI_IMPORT_UNREADABLE"
    assert r.json()["detail"]["message"]
    assert midi_client.get("/api/v1/midi/maps/user-tc1").status_code == 404


_CHANNEL_EXPECT: dict[str, dict[str, Any]] = {
    "play": {"type": "deck_play_toggle", "deck": 2},
    "cue_default": {"type": "deck_cue", "deck": 2},
    "sync_enabled": {"type": "deck_sync_toggle", "deck": 2},
    "reloop_exit": {"type": "deck_loop_exit", "deck": 2},
    "rate": {"type": "deck_pitch", "deck": 2, "lsbOffset": None},
    "volume": {"type": "mixer_channel", "deck": 2, "target": "fader"},
    "pregain": {"type": "mixer_channel", "deck": 2, "target": "trim"},
    "filterHigh": {"type": "mixer_channel", "deck": 2, "target": "eq", "band": "high"},
    "filterMid": {"type": "mixer_channel", "deck": 2, "target": "eq", "band": "mid"},
    "filterLow": {"type": "mixer_channel", "deck": 2, "target": "eq", "band": "low"},
    "pfl": {"type": "channel_cue", "deck": 2},
    "LoadSelectedTrack": {"type": "browse_load", "deck": 2},
    "hotcue_1_activate": {"type": "deck_hot_cue", "deck": 2, "slot": "A"},
    "hotcue_8_activate": {"type": "deck_hot_cue", "deck": 2, "slot": "H"},
    "beatloop_4_activate": {"type": "deck_beat_loop", "deck": 2, "beats": 4.0},
    "beatloop_0.5_activate": {"type": "deck_beat_loop", "deck": 2, "beats": 0.5},
}

_GLOBAL_EXPECT: dict[tuple[str, str], dict[str, Any]] = {
    ("[Master]", "crossfader"): {"type": "mixer_global", "target": "crossfader"},
    ("[Master]", "volume"): {"type": "mixer_global", "target": "master"},
    ("[Master]", "headMix"): {"type": "headphone_mix"},
    ("[Master]", "headVolume"): {"type": "headphone_level"},
    ("[Library]", "MoveVertical"): {"type": "browse_encoder"},
}


@pytest.mark.parametrize("key", sorted(_CHANNEL_EXPECT))
def test_channel_key_row(key: str) -> None:
    """Each [ChannelN] key maps to its action on deck N."""
    assert control_action("[Channel2]", key) == _CHANNEL_EXPECT[key]


@pytest.mark.parametrize("group_key", sorted(_GLOBAL_EXPECT))
def test_global_key_row(group_key: tuple[str, str]) -> None:
    """Each [Master] and [Library] key maps to its deckless action."""
    assert control_action(*group_key) == _GLOBAL_EXPECT[group_key]


def test_tables_hold_exactly_the_tested_rows() -> None:
    """A table row with no test above, or a channel outside 1..4, fails here."""
    assert set(CHANNEL_KEYS) | {
        "hotcue_1_activate",
        "hotcue_8_activate",
        "beatloop_4_activate",
        "beatloop_0.5_activate",
    } == set(_CHANNEL_EXPECT)
    assert set(GLOBAL_KEYS) == set(_GLOBAL_EXPECT)
    assert control_action("[Channel5]", "play") is None
    assert control_action("[Channel1]", "hotcue_9_activate") is None


@pytest.mark.parametrize(
    ("status", "midino", "want"),
    [
        (0x90, 0x0B, {"ch": 1, "kind": "note", "id": 0x0B}),
        (0x8F, 0x0B, {"ch": 16, "kind": "note", "id": 0x0B}),
        (0xB6, 0x1F, {"ch": 7, "kind": "cc", "id": 0x1F}),
        (0xE1, 0x05, {"ch": 2, "kind": "pitchbend", "id": 0}),
        (0xC0, 0x01, None),
    ],
)
def test_status_and_midino_become_the_source(status: int, midino: int, want: dict[str, Any] | None) -> None:
    """The status byte gives kind and channel, midino the id; pitchbend has no id."""
    assert midi_source(status, midino) == want


def test_options_set_invert_and_relative(midi_client: TestClient) -> None:
    """invert sets invert, selectknob sets relative, and a note-off twin is not a second binding."""
    doc = _import(midi_client)["map"]
    assert _bound(doc, "rate")["invert"] is True
    assert _bound(doc, "rate")["source"] == {"ch": 1, "kind": "pitchbend", "id": 0}
    assert _bound(doc, "MoveVertical")["relative"] is True
    assert _bound(doc, "MoveVertical")["action"] == {"type": "browse_encoder"}
    assert sum(b["action"]["type"] == "deck_play_toggle" for b in doc["bindings"]) == 1


def test_unknown_and_script_controls_become_hints(midi_client: TestClient) -> None:
    """A key with no action and a script-bound control come back as hints labelled by group and key."""
    out = _import(midi_client)
    labels = {(h["group"], h["key"]) for h in out["hints"]}
    assert labels == {("[Channel1]", "TestDeck.jogTurn"), ("[Channel1]", "keylock")}
    cites = {b["provenance"]["cite"] for b in out["map"]["bindings"]}
    assert not any("keylock" in c or "jogTurn" in c for c in cites)


def test_led_outputs_become_rules_and_the_rest_are_counted(midi_client: TestClient) -> None:
    """LedTrigger outputs become leds with on/off velocities; cue_indicator is counted as ignored."""
    out = _import(midi_client)
    leds = {rule["trigger"]["kind"]: rule for rule in out["map"]["leds"]}
    assert set(leds) == {"deck_playing", "beat_sync_enabled", "channel_cue_enabled", "hot_cue_present", "loop_engaged"}
    assert leds["deck_playing"]["out"] == {"ch": 1, "note": 0x0B, "velocityOn": 0x7F, "velocityOff": 0}
    assert leds["beat_sync_enabled"]["out"]["velocityOff"] == 1
    assert leds["hot_cue_present"]["trigger"] == {"kind": "hot_cue_present", "deck": 1, "slot": "A", "padMode": None}
    assert leds["hot_cue_present"]["out"] == {"ch": 8, "note": 0, "velocityOn": 0x2A, "velocityOff": 0}
    assert leds["loop_engaged"]["out"]["velocityOn"] == 0x7F
    assert out["ignoredOutputs"] == 1
    assert output_trigger("[Channel1]", "cue_indicator") is None
    assert set(CHANNEL_LEDS) == {"play_indicator", "sync_enabled", "pfl", "loop_enabled"}


def test_every_binding_is_unverified_mixxx_provenance(midi_client: TestClient) -> None:
    """Each binding and LED rule cites the file, its group and its key, and is unverified."""
    doc = _import(midi_client)["map"]
    assert len(doc["bindings"]) == 20
    for entry in doc["bindings"] + doc["leds"]:
        prov = entry["provenance"]
        assert prov["tier"] == "mixxx"
        assert prov["verified"] is False
        assert prov["cite"].startswith("user-tc1.midi.xml: [")
    assert _bound(doc, "LoadSelectedTrack")["provenance"]["cite"] == "user-tc1.midi.xml: [Channel2] LoadSelectedTrack"


def test_imported_document_round_trips_through_put(midi_client: TestClient) -> None:
    """PUT of the imported document validates and stores it unchanged."""
    doc = _import(midi_client)["map"]
    r = midi_client.put("/api/v1/midi/maps/user-tc1", json=doc)
    assert r.status_code == 200, r.text
    assert r.json() == doc
    assert midi_client.get("/api/v1/midi/maps/user-tc1").json() == doc
