"""Start-up timeline: one log line per launch milestone, in seconds since the engine process started.

The desktop app's start-up was measured from outside (a script timing agent routes, Mon 16 Nov 2026):
the full track index and the sampler's first listing arrive 20 to 30 s after launch, and the engine was
silent for 7 to 14 s just before. A fix cannot be proven on the installed app without restarting it
again to time it, so the engine says itself when each milestone first happened and what it cost.
The first time each milestone is reached it logs ONE line; later calls only return.

Mini-PRD:
  ✔︎ ✅ 🎯 a milestone logs once per process, with seconds since the process started and its detail
    [if] ``mark("index_served", status=304)`` runs twice [then] one line is logged [else ⛔️]
    [if] a milestone is marked [then] its line carries the seconds since process start [else ⛔️]
    [if] a milestone carries detail [then] the line names each detail key and value [else ⛔️]
  ✔︎ 🎯 busy_threads() names what else ran in the engine while a block ran (PERF round 13)
    [if] a thread spins beside the block [then] it is in top_threads() [else ⛔️]
    [if] a thread waits on an Event or queue during the block [then] it is not listed [else ⛔️]
    [if] a thread sits in time.sleep during the block [then] it is not listed [else ⛔️]
    [if] the block ends [then] the sampler thread is gone [else ⛔️]

Why busy_threads: the launch index took 4 to 6 s on a sandboxed copy of the owner's library and 16 to
47 s in his app on every restart (Wed 18 Nov 2026), and the copy cannot run what needs the network.
The only way to name the competitor is for the engine to say which threads held the interpreter while
the index was built. py-spy cannot attach on macOS here, so it reads each thread's CPU time itself
(Mach thread_info on macOS, /proc on Linux) and names it from ``threading``.
"""

from __future__ import annotations

import collections
import ctypes
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psutil

log = logging.getLogger(__name__)

#: Wall-clock second the engine process was created (the shell spawns it at launch).
PROCESS_STARTED_AT: float = psutil.Process().create_time()

_seen: set[str] = set()
_lock = threading.Lock()


def seconds_since_start() -> float:
    """Seconds since the engine process was created."""
    return time.time() - PROCESS_STARTED_AT


def mark(milestone: str, **detail: object) -> bool:
    """Log ``milestone`` the first time it is reached in this process; True when this call logged it."""
    with _lock:
        if milestone in _seen:
            return False
        _seen.add(milestone)
    fields = " ".join(f"{key}={value}" for key, value in detail.items())
    log.info("start-up timeline: %s at %.1f s after engine start %s", milestone, seconds_since_start(), fields)
    return True


#: Name of the sampler thread ``busy_threads`` runs.
BUSY_SAMPLER_THREAD = "startup-busy-sampler"
_THREAD_BASIC_INFO, _THREAD_BASIC_INFO_COUNT = 3, 10
_THREAD_IDENTIFIER_INFO, _THREAD_IDENTIFIER_INFO_COUNT = 4, 6


def _darwin_thread_cpu() -> dict[int, float]:
    """CPU seconds per live thread, keyed by the id ``threading.get_native_id`` returns (Mach thread_info)."""
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    task = ctypes.c_uint.in_dll(libc, "mach_task_self_").value
    ports = ctypes.POINTER(ctypes.c_uint)()
    count = ctypes.c_uint()
    if libc.task_threads(task, ctypes.byref(ports), ctypes.byref(count)) != 0:
        raise OSError("task_threads failed")
    cpu: dict[int, float] = {}
    try:
        for i in range(count.value):
            ident = (ctypes.c_uint64 * 3)()
            basic = (ctypes.c_int * _THREAD_BASIC_INFO_COUNT)()
            n_ident = ctypes.c_uint(_THREAD_IDENTIFIER_INFO_COUNT)
            n_basic = ctypes.c_uint(_THREAD_BASIC_INFO_COUNT)
            if (
                libc.thread_info(ports[i], _THREAD_IDENTIFIER_INFO, ident, ctypes.byref(n_ident)) == 0
                and libc.thread_info(ports[i], _THREAD_BASIC_INFO, basic, ctypes.byref(n_basic)) == 0
            ):
                # time_value_t user_time, system_time: (seconds, microseconds) each.
                cpu[ident[0]] = basic[0] + basic[1] / 1e6 + basic[2] + basic[3] / 1e6
            libc.mach_port_deallocate(task, ports[i])
    finally:
        libc.vm_deallocate(task, ctypes.cast(ports, ctypes.c_void_p), count.value * ctypes.sizeof(ctypes.c_uint))
    return cpu


def _linux_thread_cpu() -> dict[int, float]:
    """CPU seconds per live thread, keyed by tid (= ``threading.get_native_id``), from /proc."""
    tick = os.sysconf("SC_CLK_TCK")
    cpu: dict[int, float] = {}
    for task in Path("/proc/self/task").iterdir():
        try:
            fields = task.joinpath("stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue  # the thread ended between listing and reading
        cpu[int(task.name)] = (int(fields[11]) + int(fields[12])) / tick
    return cpu


def thread_cpu_seconds() -> dict[int, float]:
    """CPU seconds per live thread of this process by native id; empty where the platform has no reader."""
    if sys.platform == "darwin":
        return _darwin_thread_cpu()
    if sys.platform.startswith("linux"):
        return _linux_thread_cpu()
    return {}


class BusyThreads:
    """CPU seconds each other thread of the engine used while a block ran, by thread name."""

    def __init__(self, interval_s: float, measured_native_id: int) -> None:
        self._interval_s = interval_s
        self._measured = measured_native_id
        self._names: dict[int, str] = {}
        self._start: dict[int, float] = {}
        self._last: dict[int, float] = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=BUSY_SAMPLER_THREAD, daemon=True)

    def _sample(self) -> None:
        for t in threading.enumerate():
            if t.native_id is not None:
                self._names[t.native_id] = t.name
        self._last.update(thread_cpu_seconds())

    def _run(self) -> None:
        self._sample()
        self._start = dict(self._last)
        while not self._stop.wait(self._interval_s):
            self._sample()
        self._sample()

    def top_threads(self, n: int = 5) -> list[tuple[str, float]]:
        """The ``n`` other threads that used the most CPU during the block, with their CPU seconds.

        Threads that share a name (AnyIO request workers, pool threads) are summed under it. A thread
        born during the block counts from zero; one that ended counts to its last sample.
        """
        per_name: collections.Counter[str] = collections.Counter()
        for tid, cpu in self._last.items():
            if tid in (self._measured, self._thread.native_id):
                continue
            name = re.sub(r"\d+", "#", self._names.get(tid, "unnamed"))
            per_name[name] += cpu - self._start.get(tid, 0.0)
        return [(name, secs) for name, secs in per_name.most_common(n) if secs >= 0.05]

    def summary(self, n: int = 5) -> str:
        """One space-free log field: ``name:cpu_s,...`` (``none`` when nothing else ran)."""
        return ",".join(f"{name.replace(' ', '_')}:{secs:.1f}" for name, secs in self.top_threads(n)) or "none"


@contextmanager
def busy_threads(interval_s: float = 0.25) -> Iterator[BusyThreads]:
    """Measure the engine's other threads' CPU while the block runs (the calling thread is left out)."""
    busy = BusyThreads(interval_s, threading.get_native_id())
    busy._thread.start()
    try:
        yield busy
    finally:
        busy._stop.set()
        busy._thread.join(5)


def reached(milestone: str) -> bool:
    """True once ``milestone`` has been logged in this process."""
    with _lock:
        return milestone in _seen


def reset() -> None:
    """Forget the milestones already logged (tests only)."""
    with _lock:
        _seen.clear()
