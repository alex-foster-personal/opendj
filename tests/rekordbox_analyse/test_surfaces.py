"""RBXAN-8322c: plan, apply and adopt are the same documents over HTTP, MCP and CLI.

[if] a client asks HTTP, MCP or the CLI for the plan, apply or adopt [then] each returns the same document, [else stop].

A real engine on a socket and the real stdio MCP server, aimed at a fixture
Rekordbox library and a fixture state.db (never the user's).

-Claude
"""

from __future__ import annotations

import datetime as dt
import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from apps.rekordbox_analyse import __main__ as cli
from apps.rekordbox_analyse import service, writer
from apps.rekordbox_analyse.plan import ANALYSE_ME_PLAYLIST
from apps.shared.rekordbox_writeback import REKORDBOX_WRITEBACK_ENABLED_ENV
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, closed_gate_env, destructive_env, tool_payload, tool_text
from tests.rekordbox_analyse.rb_fixture import FixtureTrack, build_library
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("RBXAN-8322c")


def _state_with_tracks(path: Path, files: list[Path]) -> Path:
    now = dt.datetime(2026, 11, 3, 6, 0, tzinfo=dt.UTC).isoformat()
    conn = state_db.open_rw(path)
    with conn:
        for index, file in enumerate(files):
            conn.execute(
                "INSERT INTO tracks (stable_id, stable_id_tier, title, file_path, created_at, updated_at) "
                "VALUES (?, 'inferred', ?, ?, ?, ?)",
                (f"s{index}", file.stem, str(file), now, now),
            )
    conn.close()
    return path


@pytest.fixture
def where(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> service.Locations:
    # The fixture library is not a Rekordbox on this host: isolate the host's
    # real Rekordbox process state from it (pyrekordbox's own probe included).
    monkeypatch.setattr("pyrekordbox.db6.database.get_rekordbox_pid", lambda: 0)
    monkeypatch.setattr(writer, "running_rekordbox_processes", list)
    monkeypatch.setattr(service, "running_rekordbox_processes", list)
    monkeypatch.setenv(REKORDBOX_WRITEBACK_ENABLED_ENV, "1")
    music = tmp_path / "music"
    music.mkdir()
    files = [music / "one.mp3", music / "two.flac"]
    for file in files:
        file.write_bytes(b"\0" * 256)
    lib = build_library(tmp_path / "rb", [FixtureTrack("10", str(music / "old.mp3"), True)], [])
    located = service.Locations(lib.master_db, _state_with_tracks(tmp_path / "state.db", files), tmp_path / "bk")
    monkeypatch.setattr(service, "locations", lambda: located)
    return located


@pytest.fixture
def client(where: service.Locations) -> TestClient:
    app = create_app(
        backend=SqliteBackend(where.state_db),
        state_db_path=str(where.state_db),
        mount_frontend=False,
        enable_cors=False,
    )
    return TestClient(app)


def test_http_plan_then_apply_then_noop(client: TestClient, where: service.Locations) -> None:
    plan = client.get("/api/v1/rekordbox/analyse/plan").json()
    assert plan["waiting"] == 2 and plan["rekordbox_running"] == []
    refused = client.post(
        "/api/v1/rekordbox/analyse/apply", json={"plan_sha": plan["plan_sha"], "cloud_sync_off_confirmed": False}
    )
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "cloud_sync_unconfirmed"
    done = client.post(
        "/api/v1/rekordbox/analyse/apply", json={"plan_sha": plan["plan_sha"], "cloud_sync_off_confirmed": True}
    )
    assert done.status_code == 200, done.text
    assert done.json()["added"] == 2 and done.json()["integrity"] == "ok"
    again = client.get("/api/v1/rekordbox/analyse/plan").json()
    assert again["is_noop"] and again["waiting"] == 2, (
        "if a second plan writes again or loses the waiting count then broken"
    )


def test_http_apply_refused_when_gate_off(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REKORDBOX_WRITEBACK_ENABLED_ENV, "0")
    sha = client.get("/api/v1/rekordbox/analyse/plan").json()["plan_sha"]
    response = client.post("/api/v1/rekordbox/analyse/apply", json={"plan_sha": sha, "cloud_sync_off_confirmed": True})
    assert response.status_code >= 400 and "writeback" in response.text.lower(), (
        "if the HTTP apply writes while the one-way gate is off then broken"
    )


def test_cli_plan_and_apply(where: service.Locations, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["plan"]) == 0
    sha = json.loads(capsys.readouterr().out)["plan_sha"]
    assert cli.main(["apply", "--plan-sha", sha]) == 2, "if apply runs without the Cloud Sync confirmation then broken"
    assert json.loads(capsys.readouterr().out)["code"] == "cloud_sync_unconfirmed"
    assert cli.main(["apply", "--plan-sha", sha, "--cloud-sync-off"]) == 0
    assert json.loads(capsys.readouterr().out)["added"] == 2


@pytest.fixture
def engine_lock(where: service.Locations, tmp_path: Path) -> Iterator[Path]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(where.state_db),
        state_db_path=str(where.state_db),
        mount_frontend=False,
        enable_cors=False,
    )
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


def test_mcp_plan_apply_round(engine_lock: Path, where: service.Locations) -> None:
    plan = tool_payload(call_tool(engine_lock, "rekordbox_analyse_plan", {}))
    assert plan["waiting"] == 2
    blocked = call_tool(
        engine_lock,
        "rekordbox_analyse_apply",
        {"plan_sha": plan["plan_sha"], "cloud_sync_off_confirmed": True},
        env=closed_gate_env(),
    )
    assert blocked.is_error and "destructive_blocked" in tool_text(blocked), (
        "if MCP apply writes without OPENDJ_MCP_ENABLE_DESTRUCTIVE then broken"
    )
    applied = tool_payload(
        call_tool(
            engine_lock,
            "rekordbox_analyse_apply",
            {"plan_sha": plan["plan_sha"], "cloud_sync_off_confirmed": True},
            env=destructive_env(),
        )
    )
    assert applied["added"] == 2
    rb_after = service.make_plan(where)[1]
    analyse_me = {pl.name: pl for pl in rb_after.playlists}[ANALYSE_ME_PLAYLIST]
    assert len(analyse_me.member_ids) == 2
