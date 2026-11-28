"""Shared asyncio helpers for engine background schedulers."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Coroutine

log = logging.getLogger(__name__)


async def sleep_until_stop(stopping: asyncio.Event | None, seconds: float) -> None:
    """Sleep up to ``seconds``, or return early when ``stopping`` is set."""
    assert stopping is not None
    try:
        await asyncio.wait_for(stopping.wait(), timeout=seconds)
    except TimeoutError:
        return


async def drain_shielded_in_flight(
    in_flight: asyncio.Task[object],
    *,
    stop_timeout_s: float,
    timeout_warning: str,
) -> None:
    """Bounded await of a shielded in-flight round on scheduler stop; on timeout, log and return."""
    try:
        await asyncio.wait_for(asyncio.shield(in_flight), timeout=stop_timeout_s)
    except TimeoutError:
        log.warning(timeout_warning, stop_timeout_s)


def launch_scheduler_loop(
    *,
    existing_task: asyncio.Task[object] | None,
    twice_message: str,
    initial_delay_s: float,
    loop: Callable[[], Coroutine[object, object, None]],
    task_name: str,
    on_death: Callable[[asyncio.Task[object]], None],
) -> tuple[asyncio.Event, asyncio.Task[object], float]:
    """Create the stopping event, background task, and first due monotonic time."""
    if existing_task is not None:
        raise RuntimeError(twice_message)
    stopping = asyncio.Event()
    next_due = time.monotonic() + initial_delay_s
    task = asyncio.create_task(loop(), name=task_name)
    task.add_done_callback(on_death)
    return stopping, task, next_due


def log_scheduler_loop_death(
    task: asyncio.Task[object],
    *,
    message: str,
    logger: logging.Logger | None = None,
) -> None:
    """Log when a scheduler loop task ends with an exception (``message`` names the loop)."""
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        (logger or log).error(message, exc_info=error)


__all__ = [
    "drain_shielded_in_flight",
    "launch_scheduler_loop",
    "log_scheduler_loop_death",
    "sleep_until_stop",
]
