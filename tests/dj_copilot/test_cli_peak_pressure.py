"""dj-copilot peak-pressure: the peak energy pressure coach from a timeline file (issue #15257).

[if] dj-copilot peak-pressure reads a play timeline file [then] it prints the coach's score, cue and advisory as JSON, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.dj_copilot import cli

pytestmark = pytest.mark.requirement("AI-15466")


def _timeline(tmp_path: Path, rows: object) -> Path:
    path = tmp_path / "timeline.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def test_four_high_energy_plays_cue_a_release(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the timeline holds four rows with energy 7, 8, 8, 9 [then] peak-pressure exits 0 with cue release, score at least 0.70 and the release label, [else stop]."""
    rows = [{"stable_id": f"t{i}", "energy": energy, "tags": []} for i, energy in enumerate((7, 8, 8, 9))]
    assert cli.main(["peak-pressure", "--timeline-json", str(_timeline(tmp_path, rows))]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["cue"] == "release"
    assert doc["score"] >= 0.70
    assert doc["cue_label"] == "time to release a little"


def test_a_row_with_no_energy_and_no_peak_tag_is_skipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a row has no energy and no peak tag [then] it counts in skipped_unknown, is not scored, and the limitation line is still there, [else stop]."""
    rows = [
        {"stable_id": "a", "energy": 8, "tags": []},
        {"stable_id": "b", "tags": ["warmup"]},
        {"stable_id": "c", "energy": 4},
    ]
    assert cli.main(["peak-pressure", "--timeline-json", str(_timeline(tmp_path, rows))]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["skipped_unknown"] == 1
    assert doc["scored_tracks"] == 2
    assert doc["limitation"] == "Metadata energy is not crowd response."


@pytest.mark.parametrize("content", [None, '{"stable_id": "a"}', "not json"])
def test_a_missing_or_non_list_file_fails_with_one_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    """[if] the file is missing or not a JSON list [then] peak-pressure exits non-zero with one line naming the file, never a traceback, [else stop]."""
    path = tmp_path / "timeline.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert cli.main(["peak-pressure", "--timeline-json", str(path)]) != 0
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert str(path) in lines[0]
    assert "Traceback" not in captured.err
