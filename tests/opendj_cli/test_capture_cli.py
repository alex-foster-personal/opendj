"""``opendj capture still|frames``: argument handling, the home guard, and the engine round trip.

Requirements: apps/opendj_cli/capture_cli.py docstring.

[if] opendj capture sends a path outside home, a bad number, or loses the shell's record [then] fail, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.opendj_cli import capture_cli
from apps.opendj_cli.capture_cli import CaptureUsageError, capture_via_engine, parse_capture
from apps.webui.server.shell_capture import add_shell_capture_routes
from apps.webui.server.shell_commands import install_shell_command_broker

pytestmark = pytest.mark.requirement("AGENT-16000")


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    (path / "work").mkdir(parents=True)
    return path


def test_relative_still_path_is_made_absolute(home: Path) -> None:
    """[if] capture still --out shots/a.png runs from a folder in home [then] the request
    carries that folder's absolute shots/a.png [else stop]"""
    request = parse_capture(["still", "--out", "shots/a.png", "--scale", "2"], cwd=home / "work", home=home)
    assert request.body == {"mode": "still", "out_path": str(home / "work" / "shots" / "a.png"), "scale": 2.0}
    assert request.timeout_s == capture_cli.STILL_TIMEOUT_S


def test_frames_request_carries_seconds_fps_and_a_longer_wait(home: Path) -> None:
    """[if] capture frames --seconds 12 --fps 15 runs [then] the body carries them and the
    wait covers the clip [else stop]"""
    request = parse_capture(
        ["frames", "--out-dir", str(home / "clip"), "--seconds", "12", "--fps", "15"], cwd=home, home=home
    )
    assert request.body == {"mode": "frames", "out_dir": str(home / "clip"), "seconds": 12.0, "fps": 15, "scale": None}
    assert request.timeout_s == 12 + capture_cli.FRAMES_TIMEOUT_MARGIN_S


@pytest.mark.parametrize(
    "tokens",
    [
        [],
        ["video"],
        ["still"],
        ["still", "--out", "/etc/a.png"],
        ["still", "--out", "../../a.png"],
        ["still", "--out", "a.jpg"],
        ["still", "--out", "a.png", "--scale", "nan"],
        ["still", "--out", "a.png", "--scale", "9"],
        ["still", "--out", "a.png", "--bogus", "1"],
        ["frames", "--out-dir", "clip", "--fps", "15"],
        ["frames", "--out-dir", "clip", "--seconds", "12", "--fps", "0"],
        ["frames", "--out-dir", "clip", "--seconds", "12", "--fps", "7.5"],
        ["frames", "--out-dir", "clip", "--seconds", "500", "--fps", "15"],
    ],
)
def test_bad_invocations_are_refused_before_sending(tokens: list[str], home: Path) -> None:
    """[if] --out /etc/a.png, --fps 0 or any other bad argument is given [then] it is refused
    before any request [else stop]"""
    with pytest.raises(CaptureUsageError):
        parse_capture(tokens, cwd=home / "work", home=home)


def test_run_exits_1_and_sends_nothing_for_a_path_outside_home(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] run gets a still path outside home [then] exit 1 with the reason, no engine needed [else stop]"""
    assert capture_cli.run(["still", "--out", "/etc/a.png"], as_json=True) == capture_cli.EXIT_USAGE
    assert "outside the home folder" in capsys.readouterr().out


def test_round_trip_through_the_engine_route(home: Path) -> None:
    """[if] the shell claims the capture and posts its record [then] the verb returns it as
    succeeded [else stop]"""
    app = FastAPI()
    broker = install_shell_command_broker(app)
    add_shell_capture_routes(app)
    record = {"kind": "captured", "mode": "still", "path": str(home / "a.png"), "width": 10, "height": 8, "scale": 2}

    def shell_answers(_seconds: float) -> None:
        claimed = broker.claim()
        if claimed is not None:
            broker.complete(claimed[0], {"status": "succeeded", "outcome": "captured", "capture": record})

    request = parse_capture(["still", "--out", str(home / "a.png")], cwd=home, home=home)
    with TestClient(app) as client:
        result = capture_via_engine("http://testserver", request, client=client, sleep=shell_answers)
    assert result["state"] == "succeeded"
    assert result["capture"] == record
