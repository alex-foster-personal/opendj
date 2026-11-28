"""``opendj playlist summary`` mirrors the HTTP route (SETPREP-10645).

[if] CLI summary JSON drifts from GET /playlists/{id}/summary [then] fail, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.opendj_cli import EXIT_CONFIRMED, playlist_cli
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Playlist, Provenance, Track

pytestmark = pytest.mark.requirement("SETPREP-10645")

_REAL_HTTP_CLIENT = httpx.Client

NOW = "2026-11-09T12:00:00Z"
SID = "f" * 40


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    backend = InMemoryBackend()
    backend.seed_track(
        Track(
            stable_id=SID,
            duration_ms=120_000,
            bpm=128.0,
            key="8A",
            provenance={"energy": Provenance(7, "mik", 1.0, NOW, "ok")},
            created_at=NOW,
            updated_at=NOW,
        )
    )
    backend.seed_playlist(Playlist(playlist_id="pl-cli", name="CLI", items=[SID]))
    db_path = tmp_path / "state.db"
    state_db.open_rw(db_path).close()
    return TestClient(
        create_app(
            backend=backend,
            state_db_path=str(db_path),
            bind_host="127.0.0.1",
            hostname="test-host",
            lock_status_fn=lambda: None,
            mount_frontend=False,
        )
    )


def test_playlist_summary_cli_json(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] opendj playlist summary --json differs from the route [then] fail, [else stop]."""
    expected = client.get("/api/v1/playlists/pl-cli/summary").json()

    def _handler(request: httpx.Request) -> httpx.Response:
        served = client.get(request.url.path)
        return httpx.Response(served.status_code, content=served.content, headers=dict(served.headers))

    class _Target:
        base_url = "http://127.0.0.1:9"

    real_client = httpx.Client
    monkeypatch.setattr(playlist_cli, "resolve_backend_base_url", lambda lock_path=None: _Target())
    monkeypatch.setattr(
        playlist_cli.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(_handler), **kw)
    )
    code = playlist_cli.run(["summary", "pl-cli"], as_json=True)
    assert code == EXIT_CONFIRMED
    printed = json.loads(capsys.readouterr().out)
    assert printed == expected
    assert playlist_cli.summary_path("pl 1/x") == "/api/v1/playlists/pl%201%2Fx/summary"


@pytest.fixture
def pins_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from apps.opendj_cli import playlist_pins_cli
    from tests.webui.cloudsync_routes_fixtures import _make_client, _registered_machine_id, _seed_state_db

    path = tmp_path / "state" / "state.db"
    _seed_state_db(path)
    real_client = httpx.Client
    with _make_client(path) as http:
        machine_id = _registered_machine_id(http)
        requests = []
        locks = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            served = http.request(request.method, str(request.url), content=request.content, headers=request.headers)
            return httpx.Response(served.status_code, content=served.content, headers=dict(served.headers))

        def resolve(lock_path=None):
            locks.append(lock_path)
            return type("Target", (), {"base_url": "http://127.0.0.1:9"})()

        monkeypatch.setattr(playlist_pins_cli, "resolve_backend_base_url", resolve)
        monkeypatch.setattr(
            playlist_pins_cli.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
        )
        yield http, path, machine_id, requests, locks


def _rows(path: Path, table: str) -> list[tuple]:
    import sqlite3

    with sqlite3.connect(path) as conn:
        return conn.execute(f"SELECT * FROM {table}").fetchall()


@pytest.mark.requirement("PLAYLIST-16619")
@pytest.mark.parametrize("prefix,suffix", [(["--json"], []), ([], ["--json"])])
def test_pin_offline_main_roundtrip(pins_backend, capsys, tmp_path, prefix, suffix):
    """[if] CLI pins a playlist [then] report its stored policy, [else stop]."""
    from apps.opendj_cli.__main__ import main

    http, path, machine, requests, locks = pins_backend
    lock = tmp_path / "engine.lock"
    args = ["--lock", str(lock), *prefix, "playlist", "pin-offline", "cs-pl-001", "--machine-id", machine, *suffix]
    for _ in range(2):
        assert main(args) == EXIT_CONFIRMED
        result = json.loads(capsys.readouterr().out)
        stored = http.get("/api/v1/cloudsync/playlist-pins", params={"machine_id": machine}).json()
        assert result == {"machine_id": machine, "playlist_id": "cs-pl-001", "pinned": True, "pin": stored[0]}
        assert result["pin"]["playlist_name"] == "Gig Crate"
        assert result["pin"]["mode"] == "pinned"
    assert len(_rows(path, "playlist_pins")) == 1
    assert locks == [lock, lock]
    assert [r.method for r in requests] == ["PUT", "GET", "PUT", "GET"]
    assert json.loads(requests[0].content) == {"machine_id": machine, "playlist_id": "cs-pl-001", "mode": "pinned"}
    assert requests[0].url.path == "/api/v1/cloudsync/playlist-pins"
    assert dict(requests[1].url.params) == {"machine_id": machine}


@pytest.mark.requirement("PLAYLIST-16619")
def test_unpin_offline_main_tombstones_only_pin(pins_backend, capsys):
    """[if] CLI unpins [then] tombstone the pin and preserve members, [else stop]."""
    from apps.opendj_cli.__main__ import main

    http, path, machine, requests, _ = pins_backend
    assert main(["playlist", "pin-offline", "cs-pl-001", "--machine-id", machine]) == EXIT_CONFIRMED
    assert f"playlist cs-pl-001 on machine {machine}: pinned offline" in capsys.readouterr().out
    before = {table: _rows(path, table) for table in ("tracks", "track_locations", "playlist_memberships", "playlists")}
    requests.clear()
    assert main(["--json", "playlist", "unpin-offline", "cs-pl-001", "--machine-id", machine]) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == {
        "machine_id": machine,
        "playlist_id": "cs-pl-001",
        "pinned": False,
        "pin": None,
    }
    assert [r.method for r in requests] == ["POST", "GET"]
    assert requests[0].url.path == "/api/v1/cloudsync/policies/apply"
    assert json.loads(requests[0].content) == {
        "changes": {"removed_pins": [{"machine_id": machine, "playlist_id": "cs-pl-001"}]},
        "dry_run": False,
    }
    assert http.get("/api/v1/cloudsync/playlist-pins").json() == []
    assert all(_rows(path, table) == rows for table, rows in before.items())
    import sqlite3

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT deleted_at FROM playlist_pins").fetchone()[0]
    assert main(["playlist", "pin-offline", "cs-pl-001", "--machine-id", machine]) == EXIT_CONFIRMED
    capsys.readouterr()
    assert main(["playlist", "unpin-offline", "cs-pl-001", "--machine-id", machine]) == EXIT_CONFIRMED
    assert f"playlist cs-pl-001 on machine {machine}: unpinned" in capsys.readouterr().out


@pytest.mark.requirement("PLAYLIST-16619")
@pytest.mark.parametrize(
    "verb,playlist,machine_override,error",
    [
        ("pin-offline", "missing", None, "PLAYLIST_NOT_FOUND"),
        ("unpin-offline", "missing", None, "PIN_NOT_FOUND"),
        ("unpin-offline", "cs-pl-001", None, "PIN_NOT_FOUND"),
        ("pin-offline", "cs-pl-001", "missing", "MACHINE_NOT_FOUND"),
    ],
)
def test_offline_unknown_target_writes_nothing(pins_backend, capsys, verb, playlist, machine_override, error):
    """[if] a pin target is unknown [then] preserve refusal and database, [else stop]."""
    from apps.opendj_cli import EXIT_FAILED
    from apps.opendj_cli.__main__ import main

    _, path, machine, requests, _ = pins_backend
    before = _rows(path, "local_changelog")
    assert main(["playlist", verb, playlist, "--machine-id", machine_override or machine, "--json"]) == EXIT_FAILED
    result = json.loads(capsys.readouterr().out)
    assert result["error"]["code"] == error
    assert "404" in result["error"]["message"]
    assert _rows(path, "local_changelog") == before
    assert _rows(path, "playlist_pins") == []
    assert len(requests) == 1


@pytest.mark.requirement("PLAYLIST-16619")
@pytest.mark.parametrize(
    "rest",
    [
        [],
        ["cs-pl-001"],
        ["--machine-id", "m"],
        ["cs-pl-001", "--machine-id", ""],
        ["", "--machine-id", "m"],
        ["cs-pl-001", "--machine-id", "m", "extra"],
        ["cs-pl-001", "--mach", "m"],
        ["cs-pl-001", "--machine-id", "m", "--unknown"],
    ],
)
@pytest.mark.parametrize("verb", ["pin-offline", "unpin-offline"])
def test_offline_usage_never_writes(pins_backend, capsys, rest, verb):
    """[if] pin arguments are invalid [then] fail before HTTP, [else stop]."""
    from apps.opendj_cli import EXIT_FAILED
    from apps.opendj_cli.__main__ import main

    assert main(["--json", "playlist", verb, *rest]) == EXIT_FAILED
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"
    assert pins_backend[3] == []


@pytest.mark.requirement("PLAYLIST-16619")
def test_offline_policy_refusal_dependency(pins_backend, monkeypatch, capsys):
    """[if] HTTP refuses a policy [then] CLI preserves its reasons, [else stop]."""
    from apps.opendj_cli import EXIT_FAILED, playlist_pins_cli
    from apps.opendj_cli.__main__ import main

    http, path, machine, _, _ = pins_backend
    # Capture a real gate refusal, then replay it as the CLI's HTTP dependency.
    # A pinned-only playlist write does not itself introduce this cache-budget error.
    refused = http.put(
        "/api/v1/cloudsync/policies",
        json={"machine_id": machine, "asset_kind": "audio", "mode": "stream", "cache_budget_mb": 9},
    )
    assert refused.status_code == 409
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(refused.status_code, content=refused.content)

    monkeypatch.setattr(
        playlist_pins_cli.httpx, "Client", lambda **kw: _REAL_HTTP_CLIENT(transport=httpx.MockTransport(handler), **kw)
    )
    before = _rows(path, "local_changelog")
    assert main(["--json", "playlist", "pin-offline", "cs-pl-001", "--machine-id", machine]) == EXIT_FAILED
    result = json.loads(capsys.readouterr().out)
    assert result["error"]["code"] == "POLICY_VIOLATION"
    assert "409" in result["error"]["message"]
    assert "cache_budget" in result["error"]["message"]
    assert "outcome" in result["error"]["message"]
    assert len(calls) == 1
    assert _rows(path, "local_changelog") == before


@pytest.mark.requirement("PLAYLIST-16619")
@pytest.mark.parametrize(
    "verb,scenario",
    [
        ("unpin-offline", "not-written"),
        ("pin-offline", "transport"),
        ("pin-offline", "mismatch"),
        ("pin-offline", "different"),
        ("pin-offline", "readback-http"),
        ("unpin-offline", "still-present"),
        ("unpin-offline", "malformed"),
        ("pin-offline", "invalid-json"),
    ],
)
def test_offline_unconfirmed_state_fails(pins_backend, monkeypatch, capsys, verb, scenario):
    """[if] pin readback is unconfirmed [then] fail without retrying writes, [else stop]."""
    from apps.opendj_cli import EXIT_FAILED, playlist_pins_cli
    from apps.opendj_cli.__main__ import main

    machine = pins_backend[2]
    pin = {"machine_id": machine, "playlist_id": "cs-pl-001", "mode": "pinned"}
    calls = []

    def handler(request):
        calls.append(request)
        if request.method != "GET":
            return httpx.Response(
                200,
                json={"written": False}
                if scenario == "not-written"
                else pin
                if verb == "pin-offline"
                else {"written": True},
            )
        if scenario == "transport":
            raise httpx.ReadError("readback disconnected", request=request)
        if scenario == "invalid-json":
            return httpx.Response(200, text="not json")
        if scenario == "readback-http":
            return httpx.Response(503, json={"detail": {"code": "CLOUDSYNC_DB_UNAVAILABLE"}})
        if scenario == "different":
            return httpx.Response(200, json=[{**pin, "mode": "cached"}])
        return httpx.Response(
            200, json=[{}] if scenario == "malformed" else [pin] if scenario == "still-present" else []
        )

    monkeypatch.setattr(
        playlist_pins_cli.httpx, "Client", lambda **kw: _REAL_HTTP_CLIENT(transport=httpx.MockTransport(handler), **kw)
    )
    assert main(["playlist", verb, "cs-pl-001", "--machine-id", machine, "--json"]) == EXIT_FAILED
    result = json.loads(capsys.readouterr().out)
    assert "write may already have succeeded" in result["error"]["message"]
    assert len(calls) == (1 if scenario == "not-written" else 2)


@pytest.mark.requirement("PLAYLIST-16619")
def test_offline_playlist_leaf_dispatch(pins_backend, capsys):
    """[if] playlist dispatch pins or unpins [then] use policy readback, [else stop]."""
    machine = pins_backend[2]
    for verb, pinned in (("pin-offline", True), ("unpin-offline", False)):
        assert playlist_cli.run([verb, "cs-pl-001", "--machine-id", machine], as_json=True) == EXIT_CONFIRMED
        assert json.loads(capsys.readouterr().out)["pinned"] is pinned
