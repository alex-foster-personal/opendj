"""Grimp fan-out ratchet for apps.autodj.composition (#16608)."""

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
module = "apps.autodj.composition"
extracted = "apps.autodj.composition_reexports"
graph = grimp.build_graph("apps", include_external_packages=False)
fan_out = len(graph.find_modules_directly_imported_by(module))
if fan_out >= threshold:
    raise SystemExit(f"{module} fan-out {fan_out} >= {threshold}")
if extracted not in graph.modules:
    raise SystemExit(f"missing extracted module {extracted!r}")
if extracted not in graph.find_modules_directly_imported_by(module):
    raise SystemExit(f"{module} no longer imports {extracted}")
"""


def test_composition_fan_out_stays_below_coupling_threshold() -> None:
    """[if] composition coupling refactor [then] fan-out under scout threshold, [else stop]."""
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
