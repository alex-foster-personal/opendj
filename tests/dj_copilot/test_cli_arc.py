"""CLI ``--arc`` flag for play-it (issue #15726).

[if] play-it --arc build runs on a fixture library [then] the goal has arc == "build" and the output names it, [else stop].
[if] --arc is omitted [then] the output is identical to main's for the same arguments, [else stop].
[if] --arc sideways is given [then] argparse exits 2 with a usage error listing the allowed arcs, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.dj_copilot import cli
from apps.dj_copilot.set_goal import ARCS, SetGoal

pytestmark = pytest.mark.requirement("PLAY-16801")


@pytest.fixture
def tracks_json(tmp_path: Path) -> Path:
    path = tmp_path / "tracks.json"
    path.write_text(
        json.dumps(
            [
                {"stable_id": "A", "artist": "A", "bpm": 120.0, "key_camelot": "8A", "energy": 5},
                {"stable_id": "B", "artist": "B", "bpm": 124.0, "key_camelot": "9A", "energy": 6},
                {"stable_id": "C", "artist": "C", "bpm": 126.0, "key_camelot": "10A", "energy": 7},
            ]
        )
    )
    return path


@pytest.fixture
def captured_goals(monkeypatch: pytest.MonkeyPatch) -> list[SetGoal]:
    goals: list[SetGoal] = []

    def _fake_play_it(**kwargs):
        goals.append(kwargs["goal"])
        result = SimpleNamespace(
            order=["A", "B", "C"],
            per_step_scores=[1.0, 1.0, 1.0],
            per_step_trace=[],
            constraints_unmet=[],
            solve_ms=1.0,
        )
        return "po-1", result

    monkeypatch.setattr(cli, "play_it", _fake_play_it)
    return goals


def _play_it_argv(tmp_path: Path, tracks_json: Path, *extra: str) -> list[str]:
    return [
        "--db",
        str(tmp_path / "state.db"),
        "play-it",
        "--playlist",
        "pl1",
        "--tracks-json",
        str(tracks_json),
        "--duration",
        "60",
        *extra,
    ]


@pytest.mark.parametrize("arc", ARCS)
def test_arc_flag_reaches_goal(
    arc: str,
    tracks_json: Path,
    tmp_path: Path,
    captured_goals: list[SetGoal],
) -> None:
    assert cli.main(_play_it_argv(tmp_path, tracks_json, "--arc", arc)) == 0
    assert captured_goals[-1].arc == arc


def test_arc_build_is_named_in_output(
    tracks_json: Path,
    tmp_path: Path,
    captured_goals: list[SetGoal],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(_play_it_argv(tmp_path, tracks_json, "--arc", "build")) == 0
    assert captured_goals[-1].arc == "build"
    header = capsys.readouterr().out.splitlines()[0]
    assert header == "PLAY IT stored: play_order_id=po-1, tracks=3, solve_ms=1.00, arc=build"


def test_arc_omitted_output_matches_default(
    tracks_json: Path,
    tmp_path: Path,
    captured_goals: list[SetGoal],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(_play_it_argv(tmp_path, tracks_json)) == 0
    omitted_out = capsys.readouterr().out
    assert captured_goals[-1].arc == "peak_at"
    assert omitted_out.splitlines()[0] == "PLAY IT stored: play_order_id=po-1, tracks=3, solve_ms=1.00"
    assert "arc=" not in omitted_out

    assert cli.main(_play_it_argv(tmp_path, tracks_json, "--arc", "peak_at")) == 0
    assert capsys.readouterr().out == omitted_out


def test_arc_invalid_is_usage_error(
    tracks_json: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        cli.main(_play_it_argv(tmp_path, tracks_json, "--arc", "sideways"))
    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "invalid choice" in err
    for arc in ARCS:
        assert arc in err
