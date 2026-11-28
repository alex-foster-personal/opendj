"""Run the real bundle gate's historical merge4 regression specifications (#11530)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "apps" / "webui" / "frontend"


@pytest.mark.requirement("CORE-16697")
def test_merge4_align_unit_specs() -> None:
    """[if] merge4 gate regressions run [then] valid graphs pass and mutations fail, [else stop]."""
    node = shutil.which("node")
    if node is None:
        pytest.fail("UNAVAILABLE: node is required to exercise the bundle gate")
    result = subprocess.run(
        [node, "--test", "tests/unit/bundle-budget-merge4-align.test.mjs"],
        cwd=FRONTEND,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
