"""Selection played length over HTTP, CLI and MCP (LIBUX played length).

- [if] an agent POSTs stable_ids to /api/v1/tracks/played-length [then] it gets the same sum the shared estimate makes from each track duration and BPM, [else stop].
- [if] a stable_id is not in the library [then] the route answers 404 naming it, never a partial sum, [else stop].
- [if] an agent runs `opendj track played-length <ids>` or the MCP tool tracks_played_length [then] it reads the same document, [else stop].

Real app, real state.db, real socket; no doubles.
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

pytestmark = pytest.mark.requirement("LIBUX-8673")

# (stable_id, duration_ms, bpm): 236 s by the BPM rule, 150 s by the no-BPM rule.
_TRACKS = [("t-a", 300_000, 120.0), ("t-b", 200_000, None)]
_EXPECTED = {"played_s": 386.0, "total_s": 500.0, "from_mix_points": 0, "from_rule": 2, "unknown": 0}


def _state_db(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = sqlite3.connect(str(path))
    try:
        apply_migrations(conn)
        for sid, duration_ms, bpm in _TRACKS:
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, duration_ms, "
                "created_at, updated_at) VALUES (?, 'inferred', ?, '[]', ?, "
                "'2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                (sid, sid, duration_ms),
            )
            if bpm is not None:
                conn.execute(
                    "INSERT INTO track_fields (stable_id, field_name, value_json, source, confidence, "
                    "modified_at) VALUES (?, 'bpm', ?, 'inferred', 0.7, '2026-01-01T00:00:00Z')",
                    (sid, json.dumps(bpm)),
                )
        conn.commit()
    finally:
        conn.close()
    return path


def _app(tmp_path: Path) -> FastAPI:
    state = _state_db(tmp_path)
    return create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)


def test_route_sums_the_selection(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path)) as client:
        response = client.post("/api/v1/tracks/played-length", json={"stable_ids": ["t-a", "t-b"]})
    assert response.status_code == 200, response.text
    assert response.json() == _EXPECTED


def test_unknown_id_is_a_404_naming_it(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path)) as client:
        response = client.post("/api/v1/tracks/played-length", json={"stable_ids": ["t-a", "t-nope"]})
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
    assert main(["track", "played-length", "t-a", "t-b"]) == api_cli.EXIT_OK, capsys.readouterr().err
    assert json.loads(capsys.readouterr().out) == _EXPECTED


def test_cli_without_ids_prints_usage(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["track", "played-length"]) == 1
    assert "opendj track played-length <stable_id>..." in capsys.readouterr().err


def test_mcp_tool_reads_the_same_document(engine: Path) -> None:
    result = call_tool(engine, "tracks_played_length", {"stable_ids": ["t-a", "t-b"]})
    assert tool_payload(result) == _EXPECTED
