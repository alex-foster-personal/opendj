"""R-VOICE-1: a voice search or "next track" waits while a blend is near or running.

The UI mirror publishes ``transition: {state}`` with ``idle``, ``approaching``
or ``transitioning``. Only ``idle`` lets SEARCH and ADVANCE_QUEUE through; the
other two defer with ``transition_defer:<state>``. A mirror that is missing,
unreadable or names no known state defers with ``transition_defer:unknown``,
so a DJ talking during a blend never skips the incoming track by accident.

No mirror reader configured means the gate is off: that is every caller today,
until the mic daemon wires a live reader of ``GET /api/v1/state/ui-mirror``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

MirrorReader = Callable[[], Mapping[str, Any] | None]

_DEFERRING_STATES = frozenset({"approaching", "transitioning"})


def defer_reason(mirror: object) -> str | None:
    """None when no blend is near; else ``transition_defer:<state>`` (``unknown`` when unreadable)."""
    transition = mirror.get("transition") if isinstance(mirror, Mapping) else None
    state = transition.get("state") if isinstance(transition, Mapping) else None
    if state == "idle":
        return None
    if state in _DEFERRING_STATES:
        return f"transition_defer:{state}"
    return "transition_defer:unknown"


def gate(reader: MirrorReader | None) -> str | None:
    """The defer reason from ``reader``'s mirror, or None when the action may go ahead."""
    if reader is None:
        return None
    try:
        mirror = reader()
    except Exception:  # noqa: BLE001 -- any reader failure fails closed: the action waits.
        return defer_reason(None)
    return defer_reason(mirror)
