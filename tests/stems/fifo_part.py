"""Act at real moments inside a stem read, without replacing any production code.

A stem part that is a FIFO makes each reader's ``open`` wait until a writer
opens the other end. The production metadata reader and decoder read it as an
ordinary WAV, fed here, and at each open this helper can run a real writer
first, so a test reaches the moment a decode is inside the bundle without
replacing any production function (AGENTS.md "No mocks and locked real
fixtures"). Whether the bundle lock is free at that moment is read from the
lock file itself, so a decode that still holds the lock gets no writer.

:func:`after_the_lock_is_released` is for a reader whose bundle loader
refuses a FIFO part (``load_stem_bundle``): it runs a real writer the moment
the reader first lets go of the bundle lock it took, seen through the
``fcntl.flock`` audit event rather than by polling the lock.

POSIX only: Windows has no ``os.mkfifo`` and no ``fcntl``.

-Claude
"""

from __future__ import annotations

import contextlib
import functools
import os
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

HAS_FIFO: bool = hasattr(os, "mkfifo")
SKIP_REASON: str = "needs os.mkfifo and fcntl (POSIX) to hold a real decode mid-bundle; Windows has neither"


def make_fifo(part: Path) -> bytes:
    """Replace the file ``part`` with a FIFO; return the bytes it held, to feed back."""
    data = part.read_bytes()
    part.unlink()
    os.mkfifo(part)
    return data


def _lock_held(lock_path: Path) -> bool:
    import fcntl

    if not lock_path.exists():
        return False
    with lock_path.open("a+b") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False


@dataclass
class Served:
    """What :func:`serving` saw: opens under the lock, and writers run without it."""

    opens_under_lock: int = 0
    writers_run: int = 0
    errors: list[BaseException] = field(default_factory=list)


def _open_writer_end(part: Path, stop: threading.Event) -> int | None:
    """The FIFO's write end once a reader has opened it; None once ``stop`` is set."""
    while not stop.is_set():
        try:
            if stat.S_ISFIFO(os.stat(part).st_mode):
                return os.open(part, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            pass  # no reader yet (ENXIO), or the bundle is mid-swap
        time.sleep(0.002)
    return None


def _feed(fd: int, data: bytes) -> None:
    """Write ``data``, put the FIFO's times back, then close (the reader's EOF).

    Writing to a FIFO moves its mtime, which every stem identity reads; the
    times go back before the close, so the reader cannot see them moved.
    """
    before = os.fstat(fd)
    os.set_blocking(fd, True)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view) :]
    except BrokenPipeError:
        pass  # a header read closes its end early
    finally:
        os.utime(fd, ns=(before.st_atime_ns, before.st_mtime_ns))
        os.close(fd)


@contextlib.contextmanager
def serving(
    part: Path,
    data: bytes,
    lock_path: Path,
    writers: list[Callable[[], None]],
    *,
    feed_after: threading.Event | None = None,
) -> Iterator[Served]:
    """Feed ``data`` to every reader of the FIFO at ``part`` until the block exits.

    At each open made while ``lock_path`` is free, the next of ``writers``
    runs before the reader gets its bytes; an open made under the lock is
    only counted.
    """
    served = Served()
    stop = threading.Event()
    late_writers: list[threading.Thread] = []

    def run() -> None:
        while (fd := _open_writer_end(part, stop)) is not None:
            try:
                if _lock_held(lock_path):
                    served.opens_under_lock += 1
                elif writers:
                    late = _run_writer_bounded(writers.pop(0), served)
                    if late is not None:
                        late_writers.append(late)
            except BaseException as exc:  # noqa: BLE001 - reported by the test
                served.errors.append(exc)
            finally:
                if feed_after is not None and not feed_after.wait(GATE_DEADLINE_S):
                    served.errors.append(TimeoutError(f"the feed gate was not opened in {GATE_DEADLINE_S:g} s"))
                _feed(fd, data)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield served
    finally:
        stop.set()
        thread.join(timeout=30)
        for late in late_writers:
            late.join(timeout=WRITER_DEADLINE_S)


#: How long a held feed waits for its gate before the reader is fed anyway, so a test
#: whose ordering broke fails by name instead of waiting on itself.
GATE_DEADLINE_S: float = 60.0

#: How long a writer may take before the reader is fed anyway. A real writer now
#: publishes (``publish_bundle`` admits the staged bytes with ffmpeg probes), which
#: took over 10 s on a loaded CI runner (#17130 shard 1, Sun 29 Nov 2026), so the
#: deadline only has to catch a writer that never returns.
WRITER_DEADLINE_S: float = 60.0


def _run_writer_bounded(writer: Callable[[], None], served: Served) -> threading.Thread | None:
    """Run ``writer`` with a deadline; return its thread if it missed the deadline.

    The lock was free when :func:`_lock_held` looked, but the reader can take it
    before ``writer`` does (the check and the writer's blocking ``flock`` are not
    one step). A reader that then waits under the lock for this FIFO's bytes, and a
    writer that waits for that lock before they are fed, would wait on each other
    forever: a CI leg died silently at its wall budget that way (#17094, Sat 28 Nov
    2026). So the writer runs on its own thread, and past the deadline the race is
    recorded as an error (the test fails by name) and the bytes are fed so the
    reader can finish and release the lock.
    """
    done = threading.Event()

    def go() -> None:
        try:
            writer()
            served.writers_run += 1
        except BaseException as exc:  # noqa: BLE001 - reported by the test
            served.errors.append(exc)
        finally:
            done.set()

    worker = threading.Thread(target=go, daemon=True)
    worker.start()
    if done.wait(WRITER_DEADLINE_S):
        return None
    served.errors.append(
        TimeoutError(
            f"missed race: the writer did not finish in {WRITER_DEADLINE_S:g} s; most likely the reader took the "
            "bundle lock first and waits under it for this FIFO's bytes; fed them so the reader can finish"
        )
    )
    return worker


@contextlib.contextmanager
def after_the_lock_is_released(
    lock_path: Path,
    write: Callable[[], None],
    *,
    nth_release: int = 1,
    by_thread: threading.Thread | None = None,
) -> Iterator[Served]:
    """Run ``write`` once, as soon as the first holder of the lock at ``lock_path`` lets go.

    The release is observed, not polled for: every ``fcntl.flock`` raises
    the ``fcntl.flock`` audit event in the caller's thread just before the
    call, so an unlock of a descriptor naming ``lock_path`` is seen however
    briefly the lock was held. Polling with a non-blocking ``flock`` missed
    a hold of a few microseconds (an eviction claim's fingerprint), and the
    writer then never ran (#6821's pytest shard 5, Sat 17 Oct 2026). ``write``
    takes the lock itself, blocking, so it lands just after that release; a
    reader that keeps the lock through its whole read therefore gets the
    writer only after it.
    """
    import fcntl

    served = Served()
    released = threading.Event()
    stop = threading.Event()

    seen_releases = [0]

    def watch(fd: int, operation: int) -> None:
        if released.is_set() or not operation & fcntl.LOCK_UN:
            return
        if by_thread is not None and threading.current_thread() is not by_thread:
            return  # another thread's release (a harness probing the same lock)
        try:
            if not os.path.samestat(os.fstat(fd), os.stat(lock_path)):
                return
        except OSError:
            return  # not a descriptor this lock names, or the lock file is not there yet
        seen_releases[0] += 1
        if seen_releases[0] >= nth_release:
            released.set()

    def run() -> None:
        while not stop.is_set():
            if not released.wait(0.01):
                continue
            try:
                write()
                served.writers_run += 1
            except BaseException as exc:  # noqa: BLE001 - reported by the test
                served.errors.append(exc)
            return

    _install_flock_hook()
    _flock_watchers.append(watch)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield served
    finally:
        _flock_watchers.remove(watch)
        stop.set()
        thread.join(timeout=30)


#: The callbacks the ``fcntl.flock`` audit hook hands each (fd, operation)
#: to; :func:`after_the_lock_is_released` adds one for its own block.
_flock_watchers: list[Callable[[int, int], None]] = []


def _on_audit(event: str, args: tuple[object, ...]) -> None:
    if event != "fcntl.flock" or not _flock_watchers:
        return
    fd, operation = args
    if isinstance(fd, int) and isinstance(operation, int):
        for watch in tuple(_flock_watchers):  # a block may end on another thread meanwhile
            watch(fd, operation)


@functools.cache
def _install_flock_hook() -> None:
    """Add the process-wide audit hook once; a hook cannot be removed, and
    with no watcher it returns at once."""
    sys.addaudithook(_on_audit)
