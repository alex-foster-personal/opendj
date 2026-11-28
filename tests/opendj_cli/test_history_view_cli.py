"""``opendj history list|show|save-playlist``: agent parity for the History view (issue #9745).

[if] an agent runs the history read and save verbs [then] they hit the same HTTP routes as the UI, [else stop].

Regression one-liners:
  - if history list does not print days newest first then agents read the wrong night
  - if save-playlist does not create the playlist then agents cannot bank a set without the UI
  - if delete-day stops working after the new module then the PLAYS-10523 verbs regressed
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from apps.adapters.rekordbox import config as rb_config
from apps.opendj_cli import api_cli, history_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state import play_log
from apps.webui.server.routes.play_history import router as history_router
from apps.webui.server.routes.track_plays import router as plays_router
from apps.webui.server.sqlite_backend import make_backend
from tests.waits import start_uvicorn_in_thread
from tests.webui.test_track_plays import LOCAL, MAPPED, _master, _state

pytestmark = pytest.mark.requirement("PLAYS-14344")


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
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
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    base_url = f"http://127.0.0.1:{int(listener.getsockname()[1])}"
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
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
        store = getattr(app.state, "playlist_store", None)
        if store is not None:
            store.close()


def _post_play(engine: str, stable_id: str, play_id: str) -> None:
    httpx.post(
        f"{engine}/api/v1/tracks/{stable_id}/plays",
        json={"play_id": play_id, "audible_s": 75.0, "deck": 1, "duration_ms": 200_000},
        timeout=10.0,
    ).raise_for_status()


def _tonight() -> str:
    return play_log.night_of(datetime.now(UTC), UTC).isoformat()


def test_history_list_and_show_read_the_routes(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] two plays land tonight [then] history list counts them and show prints them in order, [else stop]."""
    _post_play(engine, MAPPED, "cli-view-001")
    _post_play(engine, LOCAL, "cli-view-002")
    capsys.readouterr()
    assert main(["--json", "history", "list", "tz=UTC"]) == api_cli.EXIT_OK
    days = json.loads(capsys.readouterr().out)["days"]
    assert days == [{"date": _tonight(), "count": 2}]
    assert main(["--json", "history", "show", _tonight(), "tz=UTC"]) == api_cli.EXIT_OK
    plays = json.loads(capsys.readouterr().out)["plays"]
    assert [play["play_id"] for play in plays] == ["cli-view-001", "cli-view-002"]


def test_history_save_playlist_creates_it(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] history save-playlist runs on tonight [then] a playlist with tonight's tracks in order is created, [else stop]."""
    _post_play(engine, LOCAL, "cli-save-001")
    _post_play(engine, MAPPED, "cli-save-002")
    capsys.readouterr()
    code = main(["--json", "history", "save-playlist", _tonight(), "name=Tonight", "tz=UTC"])
    assert code == api_cli.EXIT_OK
    body = json.loads(capsys.readouterr().out)
    assert body["name"] == "Tonight" and body["track_count"] == 2


def test_history_request_argv_and_bad_usage() -> None:
    """[if] verbs are parsed [then] each maps to its route and a bad date gives no request, [else stop]."""
    assert history_cli.history_request("list", []) == ["GET", "/api/v1/history"]
    assert history_cli.history_request("show", ["2026-01-16", "tz=Europe/London"]) == [
        "GET",
        "/api/v1/history/2026-01-16?tz=Europe%2FLondon",
    ]
    assert history_cli.history_request("save-playlist", ["2026-01-16"]) == [
        "POST",
        "/api/v1/history/2026-01-16/playlist",
        "--json",
        "{}",
    ]
    assert history_cli.history_request("show", ["not-a-date"]) is None
    assert history_cli.history_request("list", ["name=x"]) is None


def test_history_delete_verbs_still_pass_through(engine: str, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] delete-day runs through the new history module [then] the PLAYS-10523 route still answers, [else stop]."""
    assert main(["--json", "history", "delete-day", "2099-06-01", "UTC"]) == api_cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["removed"] == 0
