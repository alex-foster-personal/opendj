"""PlaybackGuard: the shared playback and xrun hold for background work (issue #15819)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from apps.webui.server import ahead_analysis, playback_guard
from apps.webui.server.ahead_analysis import PAUSED_XRUN_STATE, XRUN_COOLDOWN_S
from apps.webui.server.ahead_analysis_mirror import XRUN_DETECTOR_ARMED
from apps.webui.server.playback_guard import PAUSED_PLAYING_STATE, PlaybackGuard


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _mirror(*, playing: bool = False, xruns: int | None = None) -> dict[str, Any]:
    mirror: dict[str, Any] = {"decks": {"1": {"playing": playing}, "2": {"playing": False}}}
    if xruns is not None:
        mirror["xrun_sentinel"] = {"xruns": xruns, "detector": XRUN_DETECTOR_ARMED}
    return mirror


def _publish(state: SimpleNamespace, clock: _Clock, **mirror: Any) -> None:
    state.ui_mirror = _mirror(**mirror)
    state.ui_mirror_received_monotonic = clock()


def _setup() -> tuple[SimpleNamespace, _Clock, PlaybackGuard]:
    state, clock = SimpleNamespace(), _Clock()
    return state, clock, PlaybackGuard(state, clock)


def test_deck_playing_holds_as_paused_playing() -> None:
    state, clock, guard = _setup()
    _publish(state, clock, playing=True)
    assert guard.hold_reason() == "paused_playing", "if deck 1 playing is not paused_playing then broken"


def test_xrun_rise_holds_then_releases_after_cooldown() -> None:
    state, clock, guard = _setup()
    _publish(state, clock, xruns=0)
    assert guard.hold_reason() is None, "if the first xrun sample holds then broken"
    clock.t = 10.0
    _publish(state, clock, xruns=1)
    assert guard.hold_reason() == PAUSED_XRUN_STATE
    clock.t = 12.0
    _publish(state, clock, xruns=1)
    assert guard.hold_reason() == PAUSED_XRUN_STATE, "if an xrun 2 s ago is not paused_xrun then broken"
    clock.t = 10.0 + XRUN_COOLDOWN_S - 0.01
    _publish(state, clock, xruns=1)
    assert guard.hold_reason() == PAUSED_XRUN_STATE, "if the hold ends before XRUN_COOLDOWN_S then broken"
    clock.t = 10.0 + XRUN_COOLDOWN_S
    _publish(state, clock, xruns=1)
    assert guard.hold_reason() is None, "if the hold outlasts XRUN_COOLDOWN_S then broken"


def test_no_mirror_is_not_held() -> None:
    _, _, guard = _setup()
    assert guard.hold_reason() is None, "if an engine with no mirror attribute is held then broken"
    state, _, guard = _setup()
    state.ui_mirror = None
    assert guard.hold_reason() is None, "if a None mirror is held then broken"


def test_first_sample_is_baseline() -> None:
    state, clock, guard = _setup()
    _publish(state, clock, xruns=5)
    assert guard.hold_reason() is None, "if a first count of 5 holds then broken"


def test_xrun_counter_going_back_holds() -> None:
    state, clock, guard = _setup()
    _publish(state, clock, xruns=3)
    assert guard.hold_reason() is None
    clock.t = 1.0
    _publish(state, clock, xruns=0)
    assert guard.hold_reason() == PAUSED_XRUN_STATE, "if a counter reset (page reload) does not hold then broken"


def test_rise_while_playing_still_holds_after_stop() -> None:
    state, clock, guard = _setup()
    _publish(state, clock, playing=True, xruns=0)
    assert guard.hold_reason() == PAUSED_PLAYING_STATE
    clock.t = 5.0
    _publish(state, clock, playing=True, xruns=2)
    assert guard.hold_reason() == PAUSED_PLAYING_STATE, "if playback does not win over the xrun hold then broken"
    clock.t = 6.0
    _publish(state, clock, playing=False, xruns=2)
    assert guard.hold_reason() == PAUSED_XRUN_STATE, "if an xrun seen while playing is forgotten then broken"


def test_paused_playing_matches_ahead_analysis() -> None:
    assert PAUSED_PLAYING_STATE in ahead_analysis.PAUSED_STATES, (
        "if the playing state drifts from ahead-analysis then broken"
    )
    assert playback_guard.XRUN_COOLDOWN_S is ahead_analysis.XRUN_COOLDOWN_S
    assert playback_guard.PAUSED_XRUN_STATE is ahead_analysis.PAUSED_XRUN_STATE
