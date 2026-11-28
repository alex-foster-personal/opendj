"""[if] opendj adds a path [then] it shares the real HTTP ingest result, [else stop]."""

from __future__ import annotations

import json
import socket
import sqlite3

import httpx
import pytest
import uvicorn

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.api_cli import exit_for_status
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.waits import start_uvicorn_in_thread
from tests.webui.test_ingest_track import ingest_app_fixture, write_audio  # noqa: F401

pytestmark = pytest.mark.requirement("LIBM-16634")


@pytest.fixture
def endpoint(ingest_app, tmp_path):
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = listener.getsockname()[1]
    _add_test_health_route(ingest_app, "ingest-track-test")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(ingest_app, log_level="warning"),
        what="single-file ingest",
        sockets=[listener],
    )
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps(
            {
                "pid": 4242,
                "role": "opendj-engine",
                "host": "127.0.0.1",
                "port": port,
                "boot_id": "ingest-track-test",
            }
        ),
        encoding="utf-8",
    )
    try:
        yield lock, f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=0.5)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=10)


def test_cli_json_text_idempotency_and_readback(endpoint, ingest_app, tmp_path, capsys):
    lock, base = endpoint
    path = write_audio(tmp_path / "picked file.wav")
    assert main(["--lock", str(lock), "--json", "ingest", "add", str(path)]) == EXIT_CONFIRMED
    first = json.loads(capsys.readouterr().out)
    assert first["inserted"] is True
    assert first["file_path"] == str(path)
    assert main(["--lock", str(lock), "ingest", "add", str(path)]) == EXIT_CONFIRMED
    text = capsys.readouterr().out
    assert first["stable_id"] in text and str(path) in text and "already present" in text
    response = httpx.get(f"{base}/api/v1/tracks/{first['stable_id']}", timeout=15)
    assert response.status_code == 200, response.text
    assert response.json()["file_path"] == str(path)
    with sqlite3.connect(ingest_app.state.state_db_path) as conn:
        assert conn.execute("SELECT stable_id FROM tracks").fetchall() == [(first["stable_id"],)]


@pytest.mark.parametrize("kind,status", [("missing", 404), ("text", 422)])
def test_cli_relays_http_refusals(endpoint, ingest_app, tmp_path, capsys, kind, status):
    lock, _base = endpoint
    path = tmp_path / ("missing.wav" if kind == "missing" else "notes.txt")
    if kind == "text":
        path.write_text("not audio", encoding="utf-8")
    assert main(["--lock", str(lock), "ingest", "add", str(path)]) == exit_for_status(status)
    assert capsys.readouterr().err
    with sqlite3.connect(ingest_app.state.state_db_path) as conn:
        assert conn.execute("SELECT count(*) FROM tracks").fetchone()[0] == 0
    assert ingest_app.state.test_registered == []


def test_cli_requires_absolute_engine_path(capsys):
    assert main(["ingest", "add", "relative.wav"]) == EXIT_FAILED
    assert "absolute" in capsys.readouterr().err
