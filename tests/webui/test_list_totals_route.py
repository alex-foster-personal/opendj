"""List totals over HTTP, CLI and MCP (LIBUX list footer).

[if] an agent POSTs stable_ids to /api/v1/tracks/list-totals [then] it gets count, duration_ms and unknown, [else stop].
"""

from __future__ import annotations

import json
import socket
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.opendj_cli import api_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state.schema import apply_migrations
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("LIBUX-10716")

_TRACKS = [("t-a", 60_000), ("t-b", 125_000), ("t-c", None)]
_EXPECTED = {"count": 3, "duration_ms": 185_000, "unknown": 1}


def _state_db(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = sqlite3.connect(str(path))
    try:
        apply_migrations(conn)
        for sid, duration_ms in _TRACKS:
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, duration_ms, "
                "created_at, updated_at) VALUES (?, 'inferred', ?, '[]', ?, "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (sid, sid, duration_ms),
            )
        conn.commit()
    finally:
        conn.close()
    return path


def _app(tmp_path: Path) -> FastAPI:
    state = _state_db(tmp_path)
    return create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)


def test_route_sums_durations(tmp_path: Path) -> None:
    """[if] known ids are posted [then] the aggregate matches the shared summarize, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        response = client.post("/api/v1/tracks/list-totals", json={"stable_ids": ["t-a", "t-b", "t-c"]})
    assert response.status_code == 200, response.text
    assert response.json() == _EXPECTED


def test_unknown_id_is_a_404_naming_it(tmp_path: Path) -> None:
    """[if] an id is missing [then] the route answers 404 naming it, [else stop]."""
    with TestClient(_app(tmp_path)) as client:
        response = client.post("/api/v1/tracks/list-totals", json={"stable_ids": ["t-a", "t-nope"]})
    assert response.status_code == 404
    assert response.json()["detail"]["missing"] == ["t-nope"]


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    app = _app(tmp_path)
    _add_test_health_route(app, "test-boot")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    base_url = f"http://127.0.0.1:{port}"
    monkeypatch.setattr(
        api_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps({"pid": 4242, "role": "opendj-engine", "host": "127.0.0.1", "port": port, "boot_id": "test-boot"}),
        encoding="utf-8",
    )
    try:
        yield lock
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_cli_reads_the_same_document(engine: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj track list-totals runs [then] it prints the same JSON as HTTP, [else stop]."""
    assert main(["track", "list-totals", "t-a", "t-b", "t-c"]) == api_cli.EXIT_OK, capsys.readouterr().err
    assert json.loads(capsys.readouterr().out) == _EXPECTED


def test_mcp_tool_reads_the_same_document(engine: Path) -> None:
    """[if] MCP tracks_list_totals runs [then] it returns the same JSON as HTTP, [else stop]."""
    result = call_tool(engine, "tracks_list_totals", {"stable_ids": ["t-a", "t-b", "t-c"]})
    assert tool_payload(result) == _EXPECTED
