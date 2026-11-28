"""Recording minutes left on disk, measured from how fast the output file grows.

The write rate comes from the file itself, not from the source's nominal format,
so it holds for every source. Minutes left stays None until two samples show
the file growing; free space is always reported. The rate spans about the last
``RATE_WINDOW_S`` seconds of samples, and free space is read at most once per
``FREE_SPACE_TTL_S`` so a burst of status reads stays cheap (issue #10366).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: The write rate is measured from the newest sample at or before this many seconds ago.
RATE_WINDOW_S = 30.0
#: ``disk_usage`` is called at most once per this many seconds.
FREE_SPACE_TTL_S = 10.0


def _size_or_none(path: Path) -> int | None:
    try:
        return os.path.getsize(path)
    except FileNotFoundError:
        return None


@dataclass(frozen=True)
class DiskEstimate:
    disk_free_bytes: int
    disk_minutes_left: float | None
    write_rate_bytes_s: float | None


class DiskEstimator:
    """Sample free space and the output file's size; estimate minutes left."""

    def __init__(
        self,
        path: Path,
        *,
        clock: Callable[[], float],
        disk_usage: Callable[[Path], Any] | None = None,
        size_of: Callable[[Path], int | None] = _size_or_none,
    ) -> None:
        self._path = Path(path)
        self._clock = clock
        self._disk_usage = disk_usage
        self._size_of = size_of
        self._samples: list[tuple[float, int]] = []
        self._free: tuple[float, int] | None = None

    def _free_bytes(self, now: float) -> int:
        if self._free is None or now - self._free[0] >= FREE_SPACE_TTL_S:
            disk_usage = self._disk_usage or shutil.disk_usage
            self._free = (now, int(disk_usage(self._path.parent).free))
        return self._free[1]

    def sample(self) -> DiskEstimate:
        """Free space now, and the write rate and minutes left over the last window."""
        now = self._clock()
        free = self._free_bytes(now)
        size = self._size_of(self._path)
        if size is None:
            self._samples.clear()
            return DiskEstimate(disk_free_bytes=free, disk_minutes_left=None, write_rate_bytes_s=None)
        samples = self._samples
        samples.append((now, size))
        while len(samples) > 2 and samples[1][0] <= now - RATE_WINDOW_S:
            samples.pop(0)
        then, old_size = samples[0]
        elapsed = now - then
        grown = size - old_size
        if elapsed <= 0 or grown < 0:
            return DiskEstimate(disk_free_bytes=free, disk_minutes_left=None, write_rate_bytes_s=None)
        rate = grown / elapsed
        minutes = free / rate / 60.0 if rate > 0 else None
        return DiskEstimate(disk_free_bytes=free, disk_minutes_left=minutes, write_rate_bytes_s=rate)
