"""The ``setup.import-dj-app`` worker subprocess.

Contract with :mod:`apps.engine_core.jobs.runner`: stdout carries one JSON
object per line, ``{"progress": float, "message": str}``, and NOTHING else.
``apps.adapters.library_import`` prints a plain-text vendor summary
(``serato import (write)`` and the following counters) on a successful run,
so registering that CLI as the worker made a completed import fail with
``worker line is not JSON``. This adapter keeps the summary on stderr (the
runner's error tail) and emits only progress lines on stdout.
"""

from __future__ import annotations

import contextlib
import json
import sys
from collections.abc import Sequence
from typing import TextIO

EXIT_OK: int = 0


def _emitter(stream: TextIO):
    def emit(progress: float, message: str) -> None:
        stream.write(json.dumps({"progress": round(float(progress), 4), "message": message}) + "\n")
        stream.flush()

    return emit


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    vendor = args[0] if args else "library"
    progress_stream = sys.stdout
    emit = _emitter(progress_stream)
    emit(0.0, f"starting the {vendor} import")
    with contextlib.redirect_stdout(sys.stderr):
        from apps.adapters.library_import import main as import_main

        status = import_main(args)
    if status == EXIT_OK:
        emit(1.0, f"finished the {vendor} import")
    return status


if __name__ == "__main__":  # pragma: no cover - process entry point
    raise SystemExit(main())
