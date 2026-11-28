"""Tests for scripts/vocal_worker_runner.py (Windows farm-out loop).

The demucs worker itself is always stubbed here (heavy end-to-end coverage
lives in tests/vocals/test_worker_portability.py) -- these tests exercise
the runner's own control flow: STOP sentinel, the GPU gate, outbox
wrapping, and success/failure file movement.

Regression one-liners:
  - if a STOP sentinel present before the first file doesn't skip the pass then broken
  - if a busy GPU reading doesn't hold the pass then broken
  - if success doesn't write outbox/<stem>.json with worker metadata then broken
  - if success doesn't delete the input and log a done: line then broken
  - if a worker failure doesn't move the input to inbox/failed/ then broken
  - if gpu_is_busy doesn't trip on util OR mem alone then broken
  - if publication fails then partial final or temp output must not remain
  - if publication skips flush, fsync, or close before replace then broken
  - if a non-finite or non-positive poll interval starts a busy loop then broken

Split into sibling modules in this directory (issue #11040, parent #1390):
``test_worker_runner_gpu.py``, ``test_worker_runner_process_one.py``,
``test_worker_runner_run_once.py``, and ``test_worker_runner_cli.py``.
Shared helpers live in ``worker_runner_support.py``.
"""

from tests.vocals.worker_runner_support import (  # noqa: F401
    make_inbox_file,
    worker_result,
)

__all__ = ["make_inbox_file", "worker_result"]
