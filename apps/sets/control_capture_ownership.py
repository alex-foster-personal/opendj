"""Which capture path owns a control id: the exactly-once rule (private-path-redacted section 5, SETREC-05/07).

A command that reaches the engine is logged by the engine only; the page logs only controls the engine does not
support (page-owned mixer ids, hot cues, stems). Every capture slice asks this one resolver, so no control id is ever
logged by both. An id with no owner fails closed, naming the id, rather than being logged by whichever path saw it.

Web Audio (the Electron default since Fri 13 Nov 2026): the Rust engine is not running, so an engine-owned MIXER command
never reaches it and the page applies it itself. The page then owns that id (``engine_running=False``); one engine runs
at a time, so the move is still logged exactly once. Loop and cue ids stay engine-owned: the page has no capture for them.
"""

from __future__ import annotations

from typing import Final, Literal

from apps.sets.control_ids import (
    ENGINE_LOOP_CUE_CONTROL_IDS,
    ENGINE_MIXER_CONTROL_IDS,
    PAGE_LOOP_CUE_CONTROL_IDS,
    PAGE_MIXER_CONTROL_IDS,
    STEM_SET_IDS,
)

CaptureOwner = Literal["engine", "page"]

ENGINE_OWNED_CONTROL_IDS: Final[frozenset[str]] = ENGINE_MIXER_CONTROL_IDS | ENGINE_LOOP_CUE_CONTROL_IDS
PAGE_OWNED_CONTROL_IDS: Final[frozenset[str]] = PAGE_MIXER_CONTROL_IDS | PAGE_LOOP_CUE_CONTROL_IDS | STEM_SET_IDS


class UnownedControlError(ValueError):
    """A control id no capture path owns; it must not be logged until one does."""

    def __init__(self, control: str, reason: str) -> None:
        super().__init__(f"{control}: {reason}")
        self.control = control


def capture_owner(control: str, *, engine_running: bool = True) -> CaptureOwner:
    """``"engine"`` or ``"page"`` for ``control``; raises :class:`UnownedControlError` when neither or both own it."""
    if not engine_running and control in ENGINE_MIXER_CONTROL_IDS:
        return "page"
    engine, page = control in ENGINE_OWNED_CONTROL_IDS, control in PAGE_OWNED_CONTROL_IDS
    if engine and page:
        raise UnownedControlError(control, "claimed by both engine and page capture")
    if engine:
        return "engine"
    if page:
        return "page"
    raise UnownedControlError(control, "no capture path owns this control id")
