"""CLI twin of Hide in tracklists (NOWP-11487).

[if] opendj track hide-in-tracklists does not mirror PATCH [then] agents cannot hide a track, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from apps.opendj_cli import EXIT_FAILED, EXIT_OK, api_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("NOWP-11487")

SID = "c" * 40
UNKNOWN = "0" * 40
STAMP = "2026-11-10T00:00:00+00:00"


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, Path]]:
    db_path = tmp_path / "state" / "state.db"
    db_path.parent.mkdir(parents=True)
    conn = state_db.open_rw(db_path)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, file_path, created_at, updated_at) "
        "VALUES (?, 'inferred', 'hide me', '[\"Artist\"]', '/music/h.mp3', ?, ?)",
        (SID, STAMP, STAMP),
    )
    conn.commit()
    conn.close()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(db_path),
        state_db_path=str(db_path),
        mount_frontend=False,
        enable_cors=False,
        client_error_log_dir=tmp_path / "client-errors",
        client_event_log_dir=tmp_path / "client-events",
    )
    app.state.data_dir = tmp_path
    _add_test_health_route(app, "test-boot")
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
        yield base_url, lock
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_hide_and_show(engine: tuple[str, Path]) -> None:
    base_url, _lock = engine
    assert main(["track", "hide-in-tracklists", SID, "on"]) == EXIT_OK
    import httpx

    track = httpx.get(f"{base_url}/api/v1/tracks/{SID}", timeout=5).json()
    assert track["tracklist_hidden"] is True
    assert main(["track", "hide-in-tracklists", SID, "off"]) == EXIT_OK
    track = httpx.get(f"{base_url}/api/v1/tracks/{SID}", timeout=5).json()
    assert track["tracklist_hidden"] is False


def test_unknown_track_fails(engine: tuple[str, Path]) -> None:
    assert main(["track", "hide-in-tracklists", UNKNOWN, "on"]) == EXIT_FAILED


def test_bad_arg_is_usage_error() -> None:
    assert main(["track", "hide-in-tracklists", SID]) == 1
