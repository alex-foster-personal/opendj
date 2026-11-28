"""LIBUX-8678 agent parity: ``opendj playlist save-order`` and ``playlist_save_order``.

[if] an agent runs ``opendj playlist save-order <id> --by bpm`` [then] the playlist's stored order is the bpm sort, [else stop].
[if] an agent calls ``playlist_save_order`` with ``by=bpm, descending=true`` [then] the stored order is high to low, [else stop].
[if] the CLI gets both --by and --ids [then] it refuses without calling the engine, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, playlist_cli
from apps.shared.state import db as state_db
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.webui.server.app import create_app
from apps.webui.server.routes import playlist_write
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("LIBUX-8678")

HTTP_TIMEOUT_S = 30.0
BPM = {"t-001": 128.0, "t-002": 122.0, "t-003": 124.0}


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[tuple[Path, str, str]]:
    """A real engine with one three-track playlist; yields (lock, base_url, playlist_id)."""
    db_path = tmp_path / "state.db"
    conn = state_db.open_rw(db_path)
    writer = StateWriter(conn, bus=FakeEventBus(), actor="test-seed")
    try:
        for sid, bpm in BPM.items():
            writer.upsert_track(
                stable_id=sid,
                stable_id_tier="inferred",
                title=sid,
                artists=["A"],
                album=None,
                isrc=None,
                duration_ms=180_000,
                file_path=None,
            )
            writer.set_field(sid, "bpm", bpm, source="rekordbox", modified_at="2026-11-04T09:00:00Z")
    finally:
        writer.close()
        conn.close()
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(db_path), state_db_path=str(db_path), mount_frontend=False, enable_cors=False
    )
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    base = f"http://127.0.0.1:{port}"
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps({"pid": 4242, "role": "opendj-engine", "host": "127.0.0.1", "port": port, "boot_id": "test-boot"}),
        encoding="utf-8",
    )
    created = httpx.post(f"{base}/api/v1/playlists", json={"name": "Set"}, timeout=HTTP_TIMEOUT_S)
    pid = created.json()["playlist_id"]
    put = httpx.put(
        f"{base}/api/v1/playlists/{pid}/tracks",
        json={"stable_ids": list(BPM)},
        headers={"If-Match": created.headers["ETag"]},
        timeout=HTTP_TIMEOUT_S,
    )
    assert put.status_code == 200, put.text
    try:
        yield lock, base, pid
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        playlist_write.close_store(app)


def _order(base: str, pid: str) -> list[str]:
    return [
        t["stable_id"] for t in httpx.get(f"{base}/api/v1/playlists/{pid}", timeout=HTTP_TIMEOUT_S).json()["tracks"]
    ]


def test_cli_saves_a_bpm_sort(engine) -> None:
    lock, base, pid = engine
    assert playlist_cli.run(["save-order", pid, "--by", "bpm"], as_json=True, lock=lock) == EXIT_CONFIRMED
    assert _order(base, pid) == ["t-002", "t-003", "t-001"], (
        "if the CLI save does not store the sort then parity is broken"
    )


def test_mcp_saves_a_descending_sort(engine) -> None:
    lock, base, pid = engine
    payload = tool_payload(
        call_tool(lock, "playlist_save_order", {"playlist_id": pid, "by": "bpm", "descending": True})
    )
    assert payload["playlist_id"] == pid
    assert _order(base, pid) == ["t-001", "t-003", "t-002"], (
        "if the MCP save does not store the sort then parity is broken"
    )


def test_cli_refuses_both_by_and_ids(engine) -> None:
    lock, base, pid = engine
    assert playlist_cli.run(["save-order", pid, "--by", "bpm", "--ids", "x"], as_json=True, lock=lock) == EXIT_FAILED
    assert _order(base, pid) == list(BPM)
