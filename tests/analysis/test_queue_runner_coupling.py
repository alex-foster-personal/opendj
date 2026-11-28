"""Grimp fan-out ratchet for apps.analysis.queue_runner (#14968)."""

from __future__ import annotations

import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_QUALITY_REQ = _ROOT / "ops" / "quality" / "requirements.txt"
_COUPLING_THRESHOLD = 20
_PROBE = """\
import grimp
import sys

threshold = int(sys.argv[1])
runner = "apps.analysis.queue_runner"
extracted = (
    "apps.analysis.queue_runner_eligibility",
    "apps.analysis.queue_runner_settlement",
    "apps.analysis.queue_runner_pool",
    "apps.analysis.queue_runner_startup",
)
graph = grimp.build_graph("apps", include_external_packages=False)
fan_out = len(graph.find_modules_directly_imported_by(runner))
if fan_out >= threshold:
    raise SystemExit(f"{runner} fan-out {fan_out} >= {threshold}")
for module in extracted:
    if module not in graph.modules:
        raise SystemExit(f"missing extracted module {module!r}")
"""


def test_queue_runner_fan_out_stays_below_coupling_threshold() -> None:
    """[if] queue_runner coupling refactor [then] fan-out under scout threshold, [else stop]."""
    result = subprocess.run(
        [
            "uv",
            "run",
            "--isolated",
            "--no-project",
            "--with-requirements",
            str(_QUALITY_REQ),
            "python",
            "-c",
            _PROBE,
            str(_COUPLING_THRESHOLD),
        ],
        cwd=_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        f"grimp coupling probe failed (exit {result.returncode}): {result.stderr or result.stdout}"
    )
