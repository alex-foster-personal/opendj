"""scripts/montage/build_montage.py: the cut joins takes into a looping montage of the expected length.

[if] two takes are cut [then] both files come out, their length is the sum of the kept windows, [else stop].
[if] a clip window falls outside its take [then] the cut stops naming the clip, [else stop].
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.requirement("PERFMODE-17244"),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed on this runner"),
]

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/montage/build_montage.py"


def _take(root: Path, name: str, seconds: float) -> None:
    out = root / name / "main" / "take.mp4"
    out.parent.mkdir(parents=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=320x180:rate=30:duration={seconds}",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
    )


def _run(cut: list[dict], takes: Path, out: Path) -> subprocess.CompletedProcess[str]:
    """Run from the parent with RELATIVE paths, the way a person types them (absolute paths hid a concat bug)."""
    (takes / "cut.json").write_text(json.dumps(cut))
    return subprocess.run(
        [sys.executable, str(SCRIPT), "takes/cut.json", "takes", str(out.relative_to(takes.parent))],
        capture_output=True,
        check=False,
        text=True,
        cwd=takes.parent,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "MTG_SIZE_MB": "0,9"},
    )


def test_two_takes_cut_into_both_files(tmp_path: Path) -> None:
    takes = tmp_path / "takes"
    _take(takes, "scene-a", 3)
    _take(takes, "scene-b", 3)
    cut = [
        {"name": "scene-a", "start": 0.5, "end": 2.5},
        {"name": "scene-b", "start": 0.0, "end": 2.0, "crop": [0, 0, 320, 180]},
    ]
    done = _run(cut, takes, tmp_path / "out")
    assert done.returncode == 0, done.stderr
    summary = json.loads(done.stdout.strip().splitlines()[-1])
    assert summary["clips"] == 2
    assert 3.4 <= summary["seconds"] <= 4.1  # 4 s of windows less the 0.3 s loop crossfade
    assert (tmp_path / "out/montage.mp4").stat().st_size > 0
    assert (tmp_path / "out/montage.webm").stat().st_size > 0


def test_window_outside_the_take_stops_with_its_name(tmp_path: Path) -> None:
    takes = tmp_path / "takes"
    _take(takes, "scene-a", 2)
    done = _run([{"name": "scene-a", "start": 0.0, "end": 9.0}], takes, tmp_path / "out")
    assert done.returncode != 0
    assert "scene-a" in done.stdout + done.stderr
