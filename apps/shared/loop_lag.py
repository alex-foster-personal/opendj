"""Event-loop lag monitor: when the engine's asyncio loop stalls, name what held it.

The engine on silver goes up to about 25 s without answering
``/api/v1/health`` (the shell logs ``engine health check missed (N/6)``) and
nothing records why (issue #14918). This monitor has two halves:

- a loop task that sleeps :attr:`LoopLagMonitor.interval_s` and measures how
  late it woke up, which is the loop's lag;
- a daemon watchdog thread that notices while the loop is still stuck and
  snapshots the top frames of every thread at that moment, so the frame that
  blocks the loop is captured while it is still on the stack.

When the loop wakes more than :attr:`LoopLagMonitor.threshold_s` late, the
task logs ONE warning with the lag and the frames the watchdog took (paths
trimmed to file names). Every lag sample goes into a small histogram so the
pressure telemetry can report the session's p95.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from types import FrameType

log = logging.getLogger("opendj.loop_lag")

#: A loop this late is a stall worth a warning (issue #14918).
DEFAULT_THRESHOLD_S = 1.0
#: How often the loop task wakes. Four wakeups a second keep the cost far
#: under 1 ms per second of loop time.
DEFAULT_INTERVAL_S = 0.25
#: Frames kept per thread, innermost first.
DEFAULT_FRAMES_PER_THREAD = 6
#: How long stop() waits for the watchdog thread; well inside the 0.5 s
#: shared stop window (``apps.shared.shutdown_bound.STOP_STEPS_DEADLINE_S``).
STOP_JOIN_S = 0.2


def _bucket_ms(lag_ms: float) -> float:
    """The histogram bucket for one lag sample: 1 ms under 100 ms, 10 ms under 1 s, then 100 ms."""

    if lag_ms < 100.0:
        return float(math.floor(lag_ms))
    if lag_ms < 1000.0:
        return float(math.floor(lag_ms / 10.0) * 10)
    return float(math.floor(lag_ms / 100.0) * 100)


def format_thread_frames(
    frames: dict[int, FrameType],
    *,
    loop_thread_id: int | None,
    per_thread: int = DEFAULT_FRAMES_PER_THREAD,
) -> str:
    """Top frames of every thread, loop thread first, as ``file.py:line in func`` lines."""

    names = {t.ident: t.name for t in threading.enumerate()}
    order = sorted(frames, key=lambda ident: (ident != loop_thread_id, names.get(ident, "")))
    lines: list[str] = []
    for ident in order:
        label = names.get(ident, f"thread-{ident}")
        if ident == loop_thread_id:
            label += " (event loop)"
        lines.append(f"  [{label}]")
        frame: FrameType | None = frames[ident]
        depth = 0
        while frame is not None and depth < per_thread:
            code = frame.f_code
            lines.append(f"    {os.path.basename(code.co_filename)}:{frame.f_lineno} in {code.co_name}")
            frame = frame.f_back
            depth += 1
    return "\n".join(lines)


class LoopLagMonitor:
    """Measures the running loop's lag and logs one warning per stall, naming the blocking frames."""

    def __init__(
        self,
        *,
        threshold_s: float = DEFAULT_THRESHOLD_S,
        interval_s: float = DEFAULT_INTERVAL_S,
        frames_per_thread: int = DEFAULT_FRAMES_PER_THREAD,
        clock: Callable[[], float] = time.monotonic,
        logger: logging.Logger = log,
    ) -> None:
        self.threshold_s = threshold_s
        self.interval_s = interval_s
        self.frames_per_thread = frames_per_thread
        self._clock = clock
        self._log = logger
        self._lock = threading.Lock()
        self._hist: Counter[float] = Counter()
        self._samples = 0
        self._max_ms = 0.0
        self._stalls = 0
        self._busy_s = 0.0
        self._watch_busy_s = 0.0
        self._started_at: float | None = None
        self._due = 0.0
        self._stall_frames: str | None = None
        self._loop_thread_id: int | None = None
        self._task: asyncio.Task[None] | None = None
        self._watchdog: threading.Thread | None = None
        self._stop = threading.Event()

    # ----- lifecycle ---------------------------------------------------
    def start(self) -> None:
        """Start the loop task and the watchdog thread on the running loop."""

        if self._task is not None:
            return
        self._stop.clear()
        self._loop_thread_id = threading.get_ident()
        self._started_at = self._clock()
        self._due = self._started_at + self.interval_s
        self._task = asyncio.get_running_loop().create_task(self._run(), name="loop-lag-monitor")
        self._watchdog = threading.Thread(target=self._watch, name="loop-lag-watchdog", daemon=True)
        self._watchdog.start()

    async def stop(self) -> None:
        """Stop both halves without logging any lag the shutdown itself causes."""

        self._stop.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        watchdog, self._watchdog = self._watchdog, None
        if watchdog is not None:
            watchdog.join(STOP_JOIN_S)

    # ----- readings ----------------------------------------------------
    def p95_ms(self) -> float | None:
        """The session's loop lag p95 in milliseconds, or None before the first sample."""

        with self._lock:
            if self._samples == 0:
                return None
            target = math.ceil(0.95 * self._samples)
            seen = 0
            for bucket in sorted(self._hist):
                seen += self._hist[bucket]
                if seen >= target:
                    return bucket
            return max(self._hist)

    def snapshot(self) -> dict[str, float | int | None]:
        """The telemetry fields: p95, max, samples and stalls this session."""

        p95 = self.p95_ms()
        with self._lock:
            return {
                "loop_lag_p95_ms": p95,
                "loop_lag_max_ms": round(self._max_ms, 1) if self._samples else None,
                "loop_lag_samples": self._samples,
                "loop_lag_stalls": self._stalls,
            }

    def cost_fraction(self) -> float:
        """Seconds the monitor spent working per second it has run (its overhead)."""

        if self._started_at is None:
            return 0.0
        elapsed = self._clock() - self._started_at
        return 0.0 if elapsed <= 0 else (self._busy_s + self._watch_busy_s) / elapsed

    # ----- the two halves ----------------------------------------------
    async def _run(self) -> None:
        while not self._stop.is_set():
            await asyncio.sleep(max(0.0, self._due - self._clock()))
            if self._stop.is_set():
                return
            t0 = time.perf_counter()
            now = self._clock()
            lag_s = max(0.0, now - self._due)
            self._record(lag_s)
            self._due = now + self.interval_s
            self._busy_s += time.perf_counter() - t0

    def _record(self, lag_s: float) -> None:
        lag_ms = lag_s * 1000.0
        with self._lock:
            self._hist[_bucket_ms(lag_ms)] += 1
            self._samples += 1
            self._max_ms = max(self._max_ms, lag_ms)
            frames, self._stall_frames = self._stall_frames, None
            if lag_s < self.threshold_s:
                return
            self._stalls += 1
        if frames is None:
            frames = "  (the watchdog took no snapshot during this stall)"
        self._log.warning(
            "event loop blocked %.2fs (threshold %.1fs); threads while it was stuck:\n%s",
            lag_s,
            self.threshold_s,
            frames,
        )

    def _watch(self) -> None:
        tick = min(self.interval_s, self.threshold_s / 4)
        while not self._stop.wait(tick):
            t0 = time.perf_counter()
            late_s = self._clock() - self._due
            if late_s >= self.threshold_s:
                with self._lock:
                    take = self._stall_frames is None
                if take:
                    text = format_thread_frames(
                        sys._current_frames(),
                        loop_thread_id=self._loop_thread_id,
                        per_thread=self.frames_per_thread,
                    )
                    with self._lock:
                        if self._stall_frames is None:
                            self._stall_frames = text
            self._watch_busy_s += time.perf_counter() - t0


__all__ = [
    "DEFAULT_INTERVAL_S",
    "DEFAULT_THRESHOLD_S",
    "LoopLagMonitor",
    "format_thread_frames",
]
