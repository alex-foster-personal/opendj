"""JSON-lines timings for the Electron dev loop (#9388).

One line per event, each carrying ``ms``: whole milliseconds since the log was
created, read off a monotonic clock, so edit-loop speed is a number a later run
can be compared with. Every line is flushed as it is written, so a run killed
mid-start still leaves the events it reached. A log with no path records
nothing, which lets callers time unconditionally.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path


class TimingsLog:
    """Append one JSON object per event to ``path``; ``path=None`` is a no-op."""

    def __init__(self, path: Path | None, clock: Callable[[], float] = time.monotonic) -> None:
        self._path = path
        self._clock = clock
        self._start = clock()

    def event(self, name: str, **fields: object) -> None:
        """Write ``{"event": name, "ms": <ms since start>, **fields}`` as one line."""
        if self._path is None:
            return
        ms = int((self._clock() - self._start) * 1000)
        line = json.dumps({"event": name, "ms": ms, **fields})
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
