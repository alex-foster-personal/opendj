"""Set target HTTP, CLI and MCP surfaces (LIBUX-8679).

- [if] a target is PUT on a playlist [then] the summary carries it and over_s, and it persists across reads, [else stop].
- [if] a track is marked skip-in-set [then] it persists, leaves the total and is bridged for clashes, [else stop].
- [if] a skip names a track not in the playlist [then] 404 not_in_playlist, [else stop].
- [if] `opendj set summary --json` runs [then] it prints the document the HTTP route serves, [else stop].
- [if] an agent calls set_target / set_skip / set_summary over MCP [then] it gets the same summary, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Playlist, Track
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("LIBUX-8679")

IDS = ["a" * 40, "b" * 40, "c" * 40]


def _backend() -> InMemoryBackend:
    backend = InMemoryBackend()
    backend.seed_track(Track(stable_id=IDS[0], duration_ms=300_000, bpm=128.0, key="8A"))
    backend.seed_track(Track(stable_id=IDS[1], duration_ms=300_000, bpm=128.0, key="3B"))
    backend.seed_track(Track(stable_id=IDS[2], duration_ms=300_000, bpm=128.0, key="Am"))
    backend.seed_playlist(Playlist(playlist_id="pl1", name="Friday", items=list(IDS)))
    return backend


def _app(tmp_path: Path):
    db_path = tmp_path / "state.db"
    state_db.open_rw(db_path).close()
    return create_app(
        backend=_backend(),
        state_db_path=str(db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        lock_status_fn=lambda: None,
        mount_frontend=False,
    )


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(_app(tmp_path)) as c:
        yield c


def test_target_and_skip_round_trip(client: TestClient) -> None:
    base = "/api/v1/playlists/pl1"
    first = client.get(f"{base}/set-summary").json()
    assert first["target_s"] is None and first["played_s"] == pytest.approx(720)
    # 8A -> 3B is 5 steps with a letter change; 3B -> Am (8A) also 5.
    assert [(c["from_key"], c["to_key"], c["steps"], c["gross"]) for c in first["clashes"]] == [
        ("8A", "3B", 5, True),
        ("3B", "8A", 5, True),
    ]
    put = client.put(f"{base}/set-target", json={"target_s": 600})
    assert put.status_code == 200, put.text
    assert put.json()["over_s"] == pytest.approx(120)
    skip = client.put(f"{base}/set-skips/{IDS[1]}", json={"skipped": True})
    assert skip.status_code == 200, skip.text
    again = client.get(f"{base}/set-summary").json()
    assert again["target_s"] == 600 and again["skipped"] == 1 and again["skipped_ids"] == [IDS[1]]
    assert again["played_s"] == pytest.approx(480) and again["clashes"] == []
    assert again["readout"] == "~8m of 10m · 2m left"
    assert client.put(f"{base}/set-target", json={"target_s": None}).json()["target_s"] is None
    assert client.put(f"{base}/set-skips/{IDS[1]}", json={"skipped": False}).json()["skipped"] == 0


def test_skip_unknown_track_is_404(client: TestClient) -> None:
    r = client.put(f"/api/v1/playlists/pl1/set-skips/{'d' * 40}", json={"skipped": True})
    assert r.status_code == 404 and r.json()["detail"]["error"] == "not_in_playlist"
    assert client.get("/api/v1/playlists/nope/set-summary").status_code == 404
    assert client.put("/api/v1/playlists/pl1/set-target", json={"target_s": -5}).status_code == 422


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Path]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = _app(tmp_path)
    _add_test_health_route(app, "test-boot")
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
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
        thread.join(timeout=5)


def test_cli_matches_http(engine: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--lock", str(engine), "--json", "set", "target", "pl1", "60"]) == 0
    assert json.loads(capsys.readouterr().out)["target_s"] == 3600
    assert main(["--lock", str(engine), "--json", "set", "skip", "pl1", IDS[1]]) == 0
    capsys.readouterr()
    assert main(["--lock", str(engine), "--json", "set", "summary", "pl1"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["skipped_ids"] == [IDS[1]] and printed["readout"] == "~8m of 60m · 52m left"
    assert main(["--lock", str(engine), "set", "summary", "pl1"]) == 0
    assert "~8m of 60m" in capsys.readouterr().out
    assert main(["--lock", str(engine), "set", "bogus"]) != 0


def test_mcp_tools(engine: Path) -> None:
    target = tool_payload(call_tool(engine, "set_target", {"playlist_id": "pl1", "target_s": 600}))
    assert target["target_s"] == 600
    skipped = tool_payload(call_tool(engine, "set_skip", {"playlist_id": "pl1", "stable_id": IDS[1]}))
    assert skipped["skipped"] == 1
    summary = tool_payload(call_tool(engine, "set_summary", {"playlist_id": "pl1"}))
    assert summary["over_s"] == pytest.approx(-120) and summary["clashes"] == []
