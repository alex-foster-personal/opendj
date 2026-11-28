"""NOWPLAY-16832: the pure ``/now-playing`` display state from the ui-mirror."""

from __future__ import annotations

from typing import Any

import pytest

from apps.b2b_session.peer_now_playing import key_notations
from apps.webui.server.now_playing_display import DisplaySettings, display_state

NOW = "2026-11-24T21:30:00+00:00"


def _deck(n: int, *, playing: bool, position_ms: float = 0.0, key: str = "8A") -> dict[str, Any]:
    return {
        "stable_id": f"track-{n}",
        "playing": playing,
        "title": f"Title {n}",
        "artist": f"Artist {n}",
        "key": key,
        "bpm": 124.0,
        "position": {"ms": position_ms},
        "duration_ms": 360000.0,
    }


def _mirror(decks: dict[int, dict[str, Any]], gains: dict[int, float], master: int | None = None) -> dict[str, Any]:
    return {
        "decks": {str(n): deck for n, deck in decks.items()},
        "master_deck": master,
        "mixer": {"channels": {str(n): {"on_air_gain": gain} for n, gain in gains.items()}},
    }


def test_master_deck_wins_then_the_other_playing_deck_takes_over() -> None:
    both = _mirror({1: _deck(1, playing=True), 2: _deck(2, playing=True)}, {1: 1.0, 2: 1.0}, master=1)
    assert display_state(both, DisplaySettings(), NOW)["playing"]["deck"] == 1, (
        "if master deck 1 plays open then broken unless deck 1"
    )
    stopped = _mirror({1: _deck(1, playing=False), 2: _deck(2, playing=True)}, {1: 1.0, 2: 1.0}, master=1)
    assert display_state(stopped, DisplaySettings(), NOW)["playing"]["deck"] == 2, (
        "if deck 1 stops then broken unless deck 2"
    )


def test_closed_master_yields_to_the_loudest_playing_deck() -> None:
    mirror = _mirror({1: _deck(1, playing=True), 2: _deck(2, playing=True)}, {1: 0.0, 2: 0.5}, master=1)
    assert display_state(mirror, DisplaySettings(), NOW)["playing"]["deck"] == 2


def test_equal_gain_ties_to_the_lower_deck() -> None:
    mirror = _mirror({2: _deck(2, playing=True), 1: _deck(1, playing=True)}, {1: 0.7, 2: 0.7})
    assert display_state(mirror, DisplaySettings(), NOW)["playing"]["deck"] == 1


def test_after_60s_hides_title_until_a_minute_in() -> None:
    settings = DisplaySettings(title_reveal="after_60s")
    early = display_state(_mirror({1: _deck(1, playing=True, position_ms=30000)}, {1: 1.0}), settings, NOW)
    assert early["title_hidden"] is True
    assert early["playing"]["title"] is None and early["playing"]["artist"] is None
    late = display_state(_mirror({1: _deck(1, playing=True, position_ms=61000)}, {1: 1.0}), settings, NOW)
    assert late["title_hidden"] is False
    assert (late["playing"]["title"], late["playing"]["artist"]) == ("Title 1", "Artist 1")


def test_never_hides_and_always_shows() -> None:
    long_in = _mirror({1: _deck(1, playing=True, position_ms=300000)}, {1: 1.0})
    assert display_state(long_in, DisplaySettings(title_reveal="never"), NOW)["playing"]["title"] is None
    start = display_state(_mirror({1: _deck(1, playing=True)}, {1: 1.0}), DisplaySettings(title_reveal="always"), NOW)
    assert start["title_hidden"] is False and start["playing"]["title"] == "Title 1"


def test_nothing_playing_or_no_mirror_gives_no_playing_and_the_passed_clock() -> None:
    idle = display_state(_mirror({1: _deck(1, playing=False)}, {1: 1.0}), DisplaySettings(), NOW)
    assert idle["playing"] is None and idle["clock_iso"] == NOW
    none = display_state(None, DisplaySettings(), NOW)
    assert none == {"playing": None, "next": None, "variant": "poster", "clock_iso": NOW, "title_hidden": False}


def test_playing_fields_carry_keys_tempo_and_progress() -> None:
    playing = display_state(_mirror({1: _deck(1, playing=True, position_ms=45500)}, {1: 1.0}), DisplaySettings(), NOW)[
        "playing"
    ]
    assert playing["key_camelot"] == "8A" and playing["key_musical"] == key_notations("8A")[1]
    assert (playing["bpm"], playing["elapsed_s"], playing["duration_s"], playing["artwork"]) == (
        124.0,
        45.5,
        360.0,
        None,
    )


def test_next_is_the_cued_deck_unless_show_next_is_off() -> None:
    mirror = _mirror({1: _deck(1, playing=True), 2: _deck(2, playing=False)}, {1: 1.0, 2: 0.0}, master=1)
    assert display_state(mirror, DisplaySettings(), NOW)["next"] == {"title": "Title 2", "artist": "Artist 2"}
    assert display_state(mirror, DisplaySettings(show_next=False), NOW)["next"] is None


def test_result_keys_and_variant_echo() -> None:
    state = display_state(_mirror({1: _deck(1, playing=True)}, {1: 1.0}), DisplaySettings(variant="strip"), NOW)
    assert set(state) == {"playing", "next", "variant", "clock_iso", "title_hidden"}
    assert state["variant"] == "strip"


def test_settings_defaults_and_validation() -> None:
    assert DisplaySettings() == DisplaySettings(enabled=False, title_reveal="always", show_next=True, variant="poster")
    with pytest.raises(ValueError, match="title_reveal"):
        DisplaySettings(title_reveal="later")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="variant"):
        DisplaySettings(variant="tv")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="show_next"):
        DisplaySettings(show_next=1)  # type: ignore[arg-type]
