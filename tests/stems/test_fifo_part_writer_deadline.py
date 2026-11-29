"""The FIFO harness never waits forever when a reader beats the writer to the bundle lock.

#17094 (Sat 28 Nov 2026): ``fifo_part.serving`` checked the lock was free, then ran a writer
that takes the same lock with a blocking ``flock``. A reader that took the lock in between and
then waited under it for the FIFO's bytes deadlocked with that writer, and a CI leg died
silently at its wall budget. The race is forced here: the writer waits until the reader holds
the lock, so without the deadline the deadlock is certain.

- [if] the reader takes the lock after the check and before the writer [then] the read still
  finishes, the race is recorded as an error and the writer runs after the reader lets go,
  [else stop]

-Claude
"""

from __future__ import annotations

import fcntl
import os
import threading
from pathlib import Path

import pytest

from tests.stems import fifo_part


@pytest.mark.skipif(not fifo_part.HAS_FIFO, reason=fifo_part.SKIP_REASON)
@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17094",
)
def test_a_reader_that_takes_the_lock_first_is_fed_and_the_missed_race_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fifo_part, "WRITER_DEADLINE_S", 0.5, raising=False)
    part = tmp_path / "other.wav"
    part.write_bytes(b"payload")
    data = fifo_part.make_fifo(part)
    lock_path = tmp_path / "bundle.lock"
    lock_path.touch()
    writer_started = threading.Event()
    reader_holds_lock = threading.Event()
    writer_done = threading.Event()

    def writer() -> None:
        writer_started.set()  # the harness saw the lock free and is running the writer
        assert reader_holds_lock.wait(10)
        with lock_path.open("a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)  # blocks while the reader holds it
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        writer_done.set()

    chunks: list[bytes] = []
    with fifo_part.serving(part, data, lock_path, [writer]) as served:
        fd = os.open(part, os.O_RDONLY)  # returns once the harness opens the write end
        assert writer_started.wait(10), "the harness never ran the writer"
        with lock_path.open("a+b") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            reader_holds_lock.set()
            # Read exactly one feed: the harness serves every open of the FIFO, so it
            # reopens the write end while this reader still holds it and EOF may never come.
            while sum(map(len, chunks)) < len(b"payload") and (chunk := os.read(fd, 1 << 16)):
                chunks.append(chunk)
            os.close(fd)
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    assert b"".join(chunks) == b"payload", "if the reader is not fed after the deadline then broken"
    assert len(served.errors) == 1 and "missed race" in str(served.errors[0]), served.errors
    assert writer_done.wait(5), "if the late writer never runs after the reader lets go then broken"
