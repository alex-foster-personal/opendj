"""[if] opendj requests against a test engine breaks CROWDREQ-10749 [then] fail, [else stop].

CROWDREQ-10749: open --playlist P1, list, dismiss, loaded and clear.
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("CROWDREQ-10749")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    state_path = tmp_path / "data" / "state" / "state.db"
    state_db.open_rw(state_path).close()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        enable_cors=False,
        state_db_path=str(state_path),
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    lock_path = tmp_path / ".engine.lock"
    lock_path.write_text(
        json.dumps(
            {
                "pid": 4242,
                "role": "opendj-engine",
                "host": "127.0.0.1",
                "port": port,
                "boot_id": "test-boot",
            }
        ),
        encoding="utf-8",
    )
    try:
        yield Engine(base_url=f"http://127.0.0.1:{port}", port=port, lock_path=lock_path, app=app)
    finally:
        server.should_exit = True
        thread.join(timeout=0.5)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=10)


def _cli_json(engine: Engine, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict]:
    code = main(["--lock", str(engine.lock_path), "--json", "requests", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_open_playlist_then_list_is_empty(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, session = _cli_json(engine, capsys, "open", "--playlist", "P1")
    assert code == EXIT_CONFIRMED
    assert session["open"] is True
    assert session["catalog_playlist_id"] == "P1"
    assert session["free_text_allowed"] is False
    assert session["cooldown_s"] == 180

    code, listed = _cli_json(engine, capsys, "list")
    assert code == EXIT_CONFIRMED
    assert listed["requests"] == []


def test_open_with_text_and_cooldown(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, session = _cli_json(engine, capsys, "open", "--playlist", "P1", "--text", "--cooldown", "90")
    assert code == EXIT_CONFIRMED
    assert session["free_text_allowed"] is True
    assert session["cooldown_s"] == 90

    code, closed = _cli_json(engine, capsys, "close")
    assert code == EXIT_CONFIRMED
    assert closed["open"] is False
    assert closed["catalog_playlist_id"] == "P1"


def test_dismiss_loaded_and_clear_against_the_engine(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    import httpx

    created = httpx.post(
        f"{engine.base_url}/api/v1/requests",
        json={
            "stable_id": "trk-1",
            "requester_name": "the maintainer",
            "requester_key": "guest-key-1",
        },
        timeout=15.0,
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]

    code, loaded = _cli_json(engine, capsys, "loaded", request_id)
    assert code == EXIT_CONFIRMED
    assert loaded["status"] == "loaded"

    code, dismissed = _cli_json(engine, capsys, "dismiss", request_id)
    assert code == EXIT_CONFIRMED
    assert dismissed["status"] == "dismissed"

    code, listed = _cli_json(engine, capsys, "list", "--status", "new")
    assert code == EXIT_CONFIRMED
    assert listed["requests"] == []

    code, cleared = _cli_json(engine, capsys, "clear")
    assert code == EXIT_CONFIRMED
    assert cleared["removed"] == 1


def test_usage_and_dead_engine(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.lock"
    code = main(["--lock", str(missing), "--json", "requests", "list"])
    body = json.loads(capsys.readouterr().out)
    assert code == EXIT_NO_ENGINE
    assert body["error"]["code"] == "engine_not_running"

    code = main(["--json", "requests", "open"])
    body = json.loads(capsys.readouterr().out)
    assert code == EXIT_FAILED
    assert body["error"]["code"] == "usage"


def test_requests_is_not_matched_as_a_later_argument() -> None:
    """A later token named requests must not hijack playlist or library commands."""
    from apps.opendj_cli.__main__ import _run_requests

    assert _run_requests(["playlist", "requests"]) is None
    assert _run_requests(["library", "search", "requests"]) is None
