"""Test ids must not differ between two collections, or `pytest -n auto` errors before running anything.

Regression lines:
  - if a parametrize id embeds an object address (ids=repr over object()) then every xdist worker
    collects a different id, `uv run pytest -n auto` (the README command) reports "Different tests
    were collected" and runs nothing: broken (fresh public clone, Sat 5 Dec 2026)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
# The one file that broke; tests/sync/usb is outside CI's lanes, so nothing else collected it.
TARGET = "tests/sync/usb/test_eject_after_verify.py"


def _collect() -> list[str]:
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:randomly", TARGET],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    return [line for line in run.stdout.splitlines() if line.startswith(TARGET + "::")]


def test_two_collections_give_identical_ids() -> None:
    first, second = _collect(), _collect()
    assert first, "positive control: the target file collected no tests"
    assert first == second
