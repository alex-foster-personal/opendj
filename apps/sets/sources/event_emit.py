"""Shared event recording for deck-state set sources."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from ..state import Event, SetsState


def rel_session_seconds(session_started_at: datetime, *, at: datetime | None = None) -> float:
    """Seconds since ``session_started_at``, floored at zero (wall-clock based)."""
    stamp = at or datetime.now(UTC)
    return max(0.0, (stamp - session_started_at).total_seconds())


def wall_clock_ms(*, at: datetime | None = None) -> str:
    """UTC ISO-8601 stamp with millisecond precision for timeline ``wall_clock`` fields."""
    stamp = at or datetime.now(UTC)
    return stamp.isoformat(timespec="milliseconds")


def emit_recorded_event(
    *,
    state: SetsState,
    event: Event,
    on_event_cb: Callable[[Event], None] | None,
    log_label: str,
    logger: logging.Logger,
) -> None:
    try:
        state.record_event(event)
    except Exception as exc:  # pragma: no cover -- guard  # noqa: BLE001
        logger.warning("%s: record_event failed: %s", log_label, exc)
    if on_event_cb is not None:
        try:
            on_event_cb(event)
        except Exception as exc:  # pragma: no cover -- guard  # noqa: BLE001
            logger.warning("%s: on_event callback raised: %s", log_label, exc)


__all__ = [
    "emit_recorded_event",
    "rel_session_seconds",
    "wall_clock_ms",
]
