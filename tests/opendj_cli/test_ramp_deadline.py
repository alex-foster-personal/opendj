"""A tempo ramp that slows its own clock deck gets a deadline sized at the slowest ratio.

[if] a clock-deck tempo ramp is sized at its starting tempo [then] the CLI times out mid-ramp, [else stop].
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.opendj_cli.orders import RAMP_MARGIN_S, ramp_deadline_s

pytestmark = pytest.mark.requirement("AGENT-15397")

OVER: dict[str, Any] = {"unit": "bars", "n": 32}
FLOOR_S = 5.0


def _mirror() -> dict[str, Any]:
    """Deck 1 is the 120 BPM clock at ratio 1.0; deck 2 plays too."""
    return {
        "master_deck": 1,
        "decks": {
            "1": {"playing": True, "effective_bpm": 120.0, "pitch": 1.0},
            "2": {"playing": True, "effective_bpm": 120.0, "pitch": 1.0},
        },
    }


TODAY_S = 32 * 4 * 0.5 + RAMP_MARGIN_S


def test_tempo_ramp_on_the_clock_deck_is_sized_at_the_slowest_ratio() -> None:
    command = {"type": "tempo", "deck": 1, "ratio": 0.5}
    assert ramp_deadline_s(OVER, FLOOR_S, _mirror(), command) >= 128.0 + RAMP_MARGIN_S


def test_tempo_ramp_on_another_deck_keeps_todays_deadline() -> None:
    command = {"type": "tempo", "deck": 2, "ratio": 0.5}
    assert ramp_deadline_s(OVER, FLOOR_S, _mirror(), command) == TODAY_S


def test_non_tempo_ramp_keeps_todays_deadline() -> None:
    command = {"type": "fader", "deck": 1, "value": 0.0}
    assert ramp_deadline_s(OVER, FLOOR_S, _mirror(), command) == TODAY_S


def test_a_caller_passing_no_command_keeps_todays_deadline() -> None:
    assert ramp_deadline_s(OVER, FLOOR_S, _mirror()) == TODAY_S
