"""A host without python-rtmidi skips the capture probe tests instead of failing collection.

The probe imports rtmidi at load, and `test_capture.py` loads the probe at module
scope, so before the skip guard a missing driver was a collection error that
aborted every pytest shard (#3494). Each case runs pytest in a subprocess.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CAPTURE_TESTS = REPO_ROOT / "tests" / "controller_probe" / "test_capture.py"

BLOCK_RTMIDI = 'import sys\nsys.modules["rtmidi"] = None\n'


def _run_capture_tests(tmp_path: Path, *plugin_args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ | {"PYTHONPATH": os.pathsep.join(filter(None, [str(tmp_path), os.environ.get("PYTHONPATH")]))}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *plugin_args, str(CAPTURE_TESTS)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


@pytest.mark.requirement("CTRL-02")
def test_capture_tests_skip_when_rtmidi_cannot_import(tmp_path: Path) -> None:
    """[if] rtmidi cannot be imported [then] test_capture.py is skipped with exit 0 or 5, never a collection error, [else stop]."""
    (tmp_path / "block_rtmidi_plugin.py").write_text(BLOCK_RTMIDI, encoding="utf-8")
    proc = _run_capture_tests(tmp_path, "-p", "block_rtmidi_plugin", "-rs")
    out = proc.stdout + proc.stderr
    assert proc.returncode in (0, 5), out
    assert "skipped" in out, out
    assert "error" not in proc.stdout.lower(), out


@pytest.mark.requirement("CTRL-02")
def test_capture_tests_still_run_when_rtmidi_imports(tmp_path: Path) -> None:
    """[if] rtmidi imports normally [then] every test in test_capture.py runs and passes, none skipped, [else stop]."""
    pytest.importorskip("rtmidi", reason="python-rtmidi is not installed on this host")
    proc = _run_capture_tests(tmp_path)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert " passed" in proc.stdout, out
    assert "skipped" not in proc.stdout, out
