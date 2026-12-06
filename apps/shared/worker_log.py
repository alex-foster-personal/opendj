"""A job worker's own words in the engine log: bounded and scrubbed (STEM-17243).

Stems separation (and every other engine job) runs as a subprocess whose
stdout and stderr the engine pipes. Before this, the chassis kept a worker's
stderr only on its job row and the library lane let it fall wherever the
engine's own stderr went, so the log bundle a user sends after a failed
separation said nothing about the worker at all (alpha.3 acceptance:
0 mentions of the worker in every data-dir log).

What reaches the log: one line when the worker starts (the script name and the
pid, never the argv: it carries data-dir paths), and when it ends one line with
the exit code plus at most ``TAIL_LINES`` of its last stderr lines, each cut to
``LINE_CHARS`` and passed through :func:`apps.shared.telemetry.scrub.scrub_string`,
which replaces rooted paths and bare audio filenames with ``<path.ext>`` and
token-shaped strings with a placeholder.

-Claude
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
from collections import deque
from collections.abc import Iterable, Sequence
from pathlib import PurePath
from typing import IO

from apps.shared.telemetry.scrub import scrub_string

#: Most stderr lines one worker ending may put in the engine log.
TAIL_LINES: int = 20
#: Longest single stderr line kept, after scrubbing.
LINE_CHARS: int = 300
#: Process identity for a library-lane worker (fleet process-identity rule).
LANE_WORKER_SERVICE_ID: str = "com.opendj.library-lane-worker"


class WorkerFailedError(RuntimeError):
    """A worker exited non-zero. The message is the scrubbed reason it gave."""


def worker_label(argv: Sequence[str]) -> str:
    """The worker's script or module name, e.g. ``stems_local_worker.py``.

    The first ``*.py`` argument, else the module after ``-m``, else the
    executable's basename. Never a full path: argv carries the data dir.
    """
    for index, arg in enumerate(argv):
        if arg.endswith(".py"):
            return PurePath(arg).name
        if arg == "-m" and index + 1 < len(argv):
            return argv[index + 1]
    return PurePath(argv[0]).name if argv else "<no argv>"


def bounded_tail(lines: Iterable[str]) -> list[str]:
    """The last ``TAIL_LINES`` non-blank lines, each scrubbed and cut to ``LINE_CHARS``."""
    kept: deque[str] = deque(maxlen=TAIL_LINES)
    for line in lines:
        text = line.rstrip()
        if text.strip():
            kept.append(text)
    out = []
    for text in kept:
        clean = scrub_string(text)
        out.append(clean if len(clean) <= LINE_CHARS else clean[: LINE_CHARS - 3] + "...")
    return out


def failure_reason(lines: Sequence[str]) -> str | None:
    """The worker's last ``error:`` sentence, else its last stderr line, scrubbed."""
    tail = bounded_tail(lines)
    for text in reversed(tail):
        stripped = text.strip()
        if stripped.startswith("error:"):
            return stripped.removeprefix("error:").strip()
    return tail[-1].strip() if tail else None


def log_worker_start(logger: logging.Logger, what: str, label: str, pid: int) -> None:
    logger.info("%s worker %s started, pid %d", what, label, pid)


def log_worker_exit(logger: logging.Logger, what: str, label: str, returncode: int, stderr: Iterable[str]) -> None:
    """One line for the exit, then the bounded stderr tail. WARNING when it failed."""
    level = logging.INFO if returncode == 0 else logging.WARNING
    tail = bounded_tail(stderr)
    logger.log(level, "%s worker %s exited %d, %d stderr line(s) follow", what, label, returncode, len(tail))
    for text in tail:
        logger.log(level, "%s worker %s stderr: %s", what, label, text)


def _drain(stream: IO[bytes] | None, sink: deque[str]) -> None:
    if stream is None:
        return
    for raw in iter(stream.readline, b""):
        sink.append(raw.decode("utf-8", errors="replace"))
    stream.close()


def run_worker_logged(argv: Sequence[str], *, what: str, logger: logging.Logger) -> None:
    """Run ``argv`` to its end with both pipes drained and bounded; log start and exit.

    Blocks until the worker exits, as the ``subprocess.run`` it replaces did,
    so the worker never outlives its caller. Raises :class:`WorkerFailedError`
    naming the worker's own reason on a non-zero exit, so a lane item's failure
    reason is the worker's sentence rather than ``returned non-zero exit status 1``.
    """
    label = worker_label(argv)
    stderr: deque[str] = deque(maxlen=TAIL_LINES * 4)
    stdout: deque[str] = deque(maxlen=TAIL_LINES)
    proc = subprocess.Popen(
        list(argv),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "AF_SERVICE_ID": LANE_WORKER_SERVICE_ID},
    )
    log_worker_start(logger, what, label, proc.pid)
    drains = [
        threading.Thread(target=_drain, args=(proc.stdout, stdout), name=f"{label}-stdout", daemon=True),
        threading.Thread(target=_drain, args=(proc.stderr, stderr), name=f"{label}-stderr", daemon=True),
    ]
    for thread in drains:
        thread.start()
    returncode = proc.wait()
    for thread in drains:
        thread.join()
    log_worker_exit(logger, what, label, returncode, stderr)
    if returncode != 0:
        reason = failure_reason(list(stderr)) or f"no stderr; last stdout: {bounded_tail(stdout)[-1:]}"
        raise WorkerFailedError(f"{label} exited {returncode}: {reason}")


__all__ = [
    "LANE_WORKER_SERVICE_ID",
    "LINE_CHARS",
    "TAIL_LINES",
    "WorkerFailedError",
    "bounded_tail",
    "failure_reason",
    "log_worker_exit",
    "log_worker_start",
    "run_worker_logged",
    "worker_label",
]
