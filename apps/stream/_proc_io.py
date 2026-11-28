"""Shared ffmpeg process stdin and stderr helpers for encoder and RTMP."""

from __future__ import annotations

import contextlib

STDERR_TAIL_BYTES = 8 * 1024


def _feed(self) -> None:
    stdin = self._pipe("stdin")
    while True:
        with self._cond:
            while not self._queue and not self._stopping:
                self._cond.wait()
            if not self._queue:
                break
            pcm = self._queue.popleft()
        try:
            stdin.write(pcm)
        except (BrokenPipeError, ValueError):
            return  # the encoder died; encoded_chunks reports its exit
    with contextlib.suppress(BrokenPipeError):
        stdin.close()


def _read_stderr(self) -> None:
    stderr = self._pipe("stderr")
    while data := stderr.read(4096):
        with self._cond:
            self._stderr_tail += data
            del self._stderr_tail[:-STDERR_TAIL_BYTES]
