"""REC remembered-input reads the live daemon through both public CLI entrypoints.

[if] a choice exists [then] the daemon's complete JSON is printed, [else stop].
[if] no choice exists [then] remembered is null and exit is zero, [else stop].
[if] the store cannot be read [then] its error remains visible, [else stop].
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main
from apps.sets.recorder_service import RecorderService
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401

pytestmark = [pytest.mark.requirement("SET-10"), pytest.mark.requirement("SET-12842")]
REMEMBERED_PATH = "/api/sets/recorder/remembered-input"


@pytest.fixture
def recorder(engine: Engine, tmp_path: Path) -> RecorderService:
    service = RecorderService(sets_root=tmp_path / "sets", db_path=tmp_path / "sets" / "sets.db", capture_enabled=False)
    engine.app.state.sets_recorder_service = service
    return service


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize(
    "choice", [None, {"kind": "device", "name": "BlackHole 2ch"}, {"kind": "none"}, {"kind": "master"}]
)
def test_remembered_input_matches_daemon(
    engine: Engine,
    recorder: RecorderService,
    capsys: pytest.CaptureFixture[str],
    choice: dict[str, str] | None,
    as_json: bool,
) -> None:
    if choice is not None:
        recorder._remember_input(choice)
    response = httpx.get(engine.base_url + REMEMBERED_PATH)
    assert response.status_code == 200
    flags = ["--json"] if as_json else []
    assert main([*flags, "--lock", str(engine.lock_path), "rec", "remembered-input"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload == response.json()
    assert captured.err == ""
    if choice is None:
        assert payload == {"remembered": None}
    elif choice["kind"] == "device":
        assert payload["remembered"]["name"] == "BlackHole 2ch"
    else:
        assert payload == {"remembered": {"kind": choice["kind"], "name": None}}


@pytest.mark.parametrize("store", ["absent", "named", "malformed", "unreadable"])
def test_module_entrypoint_preserves_daemon_payload(
    engine: Engine,
    recorder: RecorderService,
    store: str,
) -> None:
    if store == "named":
        recorder._remember_input({"kind": "device", "name": "Scarlett 2i2"})
    elif store == "malformed":
        recorder.remembered_input_path.parent.mkdir(parents=True, exist_ok=True)
        recorder.remembered_input_path.write_text("not json", encoding="utf-8")
    elif store == "unreadable":
        recorder.remembered_input_path.mkdir(parents=True)
    response = httpx.get(engine.base_url + REMEMBERED_PATH)
    result = subprocess.run(
        [sys.executable, "-m", "apps.opendj_cli", "--json", "--lock", str(engine.lock_path), "rec", "remembered-input"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if store in {"malformed", "unreadable"}:
        assert response.status_code == 500
        assert result.returncode == EXIT_FAILED
        assert result.stdout == ""
        assert json.loads(result.stderr) == response.json()
        assert str(recorder.remembered_input_path) in response.json()["detail"]
    else:
        assert response.status_code == 200
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == response.json()
        assert result.stderr == ""


@pytest.mark.parametrize("rest", [[], ["unknown"], ["remembered-input", "extra"]])
def test_rec_refuses_invalid_usage(rest: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json", "rec", *rest]) == EXIT_FAILED
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"


def test_remembered_input_requires_daemon(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json", "--lock", str(tmp_path / "missing.lock"), "rec", "remembered-input"]) == EXIT_NO_ENGINE
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "engine_not_running"
