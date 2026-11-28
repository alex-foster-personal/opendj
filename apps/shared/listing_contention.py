"""In-process gate: background library work yields while track listings run (#11328).

``GET /api/v1/tracks`` and the index body builder hold :func:`scope` so
path-availability refresh and (when colocated) library_availability defer
GIL-heavy stat and ``open_rw`` work for the handler's duration.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

_YIELD_SLEEP_S: float = 0.01

_lock = threading.Lock()
_depth = 0


def active() -> bool:
    with _lock:
        return _depth > 0


@contextmanager
def scope() -> Iterator[None]:
    global _depth
    with _lock:
        _depth += 1
    try:
        yield
    finally:
        with _lock:
            _depth -= 1


def release_gil_once(*, stop: threading.Event | None = None) -> None:
    """Sleep briefly so a listing request thread can run."""
    if stop is not None and stop.is_set():
        return
    time.sleep(_YIELD_SLEEP_S)


def wait_for_clearance(*, stop: threading.Event, poll_s: float = _YIELD_SLEEP_S) -> bool:
    """Wait until no listing holds the gate. False when ``stop`` is set first."""
    while active():
        if stop.wait(timeout=poll_s):
            return False
        release_gil_once(stop=stop)
    return True


__all__ = ["active", "release_gil_once", "scope", "wait_for_clearance"]
