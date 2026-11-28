"""``opendj history``: CLI twin of play delete routes (PLAYS-10523).

[if] an agent runs history delete-play or delete-day [then] it hits the same HTTP routes, [else stop].

Regression one-liners:
  - if bad arity reaches the engine then usage is broken
  - if unknown play_id does not name 404 then agents cannot detect failure
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.opendj_cli import api_cli
from apps.opendj_cli.__main__ import main
from apps.webui.server.routes.play_history import router as history_router
from apps.webui.server.routes.track_plays import router as plays_router
from apps.webui.server.sqlite_backend import make_backend
from tests.waits import start_uvicorn_in_thread
from tests.webui.test_track_plays import MAPPED, _master, _state

pytestmark = pytest.mark.requirement("PLAYS-10523")


def _client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    master, state = tmp_path / "master.plain.db", tmp_path / "state.db"
    _master(master)
    _state(state)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", master)
    monkeypatch.setattr(rb_config, "STATE_DB", state)
    app = FastAPI()
    app.state.backend = make_backend()
    app.state.state_db_path = state
    app.include_router(plays_router, prefix="/api/v1")
    app.include_router(history_router, prefix="/api/v1")
    return TestClient(app), state


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    client, _state_path = _client(tmp_path, monkeypatch)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    base_url = f"http://127.0.0.1:{int(listener.getsockname()[1])}"
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(client.app, log_level="warning"), what="the engine", sockets=[listener]
    )
    monkeypatch.setattr(
        api_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield base_url
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def _post_play(engine: str, play_id: str) -> None:
    import httpx

    httpx.post(
        f"{engine}/api/v1/tracks/{MAPPED}/plays",
        json={"play_id": play_id, "audible_s": 75.0, "deck": 1, "duration_ms": 200_000},
        timeout=10.0,
    ).raise_for_status()


def test_history_delete_play_prints_counts(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] delete-play succeeds [then] JSON counts print and exit 0, [else stop]."""
    _post_play(engine, "cli-play-001")
    assert main(["history", "delete-play", MAPPED, "cli-play-001"]) == api_cli.EXIT_OK
    body = json.loads(capsys.readouterr().out)
    assert body["opendj_play_count"] == 0
    assert body["deleted"] is True


def test_history_delete_day_prints_removed(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] delete-day runs [then] removed is printed, [else stop]."""
    _post_play(engine, "cli-day-001")
    assert main(["--json", "history", "delete-day", "2099-06-01", "UTC"]) == api_cli.EXIT_OK
    body = json.loads(capsys.readouterr().out)
    assert body["removed"] == 0


def test_history_bad_arity_prints_usage(
    engine: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] arity is wrong [then] usage on stderr and no engine call, [else stop]."""

    def boom(*_a, **_k):
        raise AssertionError("engine must not be called")

    monkeypatch.setattr(api_cli, "resolve_backend_base_url", boom)
    assert main(["history", "delete-play", MAPPED]) == 1
    assert "opendj history delete-play" in capsys.readouterr().err
    assert main(["history", "delete-day", "not-a-date"]) == 1


def test_history_delete_unknown_play_fails(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] play_id is unknown [then] exit non-zero and output names 404, [else stop]."""
    code = main(["--json", "history", "delete-play", MAPPED, "missing-99"])
    assert code != api_cli.EXIT_OK
    err = capsys.readouterr().err + capsys.readouterr().out
    assert "404" in err or "PLAY_NOT_FOUND" in err
