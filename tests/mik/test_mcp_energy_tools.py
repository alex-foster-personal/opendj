"""MCP energy tools over a real stdio server and a real engine socket (MIKBF-05).

- [if] an agent walks status, plan, stage, collect [then] each tool returns the engine route's document, [else stop].
- [if] the engine refuses a step [then] the tool is an error carrying the engine's code, never an empty result, [else stop].
- [if] OPENDJ_MCP_ENABLE_DESTRUCTIVE is not set [then] deleting copies is refused before the engine is touched, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from apps.mik import load as loader
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.mik.backfill_support import SEGMENTS, Lib, sid
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, destructive_env, tool_payload, tool_text
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("MIKBF-05")


@pytest.fixture
def energy_engine(lib: Lib, ingest_cfg: Path, tmp_path: Path, write_verdicts) -> Iterator[Path]:
    """A real engine on a real socket over the on-disk library; yields its lock file."""
    lib.track("a", "Music/a.mp3")
    lib.track("b", "Music/b.mp3")
    write_verdicts({field: "passed" for field in loader.GATED_FIELDS})
    state = lib.library.state_db
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)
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


def test_an_agent_walks_the_whole_backfill_loop(energy_engine: Path, lib: Lib, make_mik_store) -> None:
    status = tool_payload(call_tool(energy_engine, "energy_status", {}))
    assert status["denominator"] == "present" and status["present"] == 2
    assert status["without_mik_energy"]["needs_fresh_analysis"] == 2

    plan = tool_payload(call_tool(energy_engine, "energy_backfill_plan", {"limit": 1}))
    assert plan["to_analyze"]["files"] == 2 and len(plan["next"]) == 1

    dry = tool_payload(call_tool(energy_engine, "energy_backfill_stage", {}))
    assert dry["mode"] == "dry-run" and dry["copied"] is False and not lib.ingest.exists()

    staged = tool_payload(call_tool(energy_engine, "energy_backfill_stage", {"live": True}))
    batch = Path(staged["batch_dir"])
    assert sorted(path.name for path in batch.glob("*.mp3")) == ["a.mp3", "b.mp3"]
    assert staged["open_command"].startswith("open -a 'Mixed In Key 11' ")

    store = make_mik_store(
        [
            {"path": str(batch / "a.mp3"), "energy": 7.0, "segments": SEGMENTS},
            {"path": str(batch / "b.mp3"), "energy": 3.0, "segments": SEGMENTS},
        ]
    )
    arguments = {"batch_dir": str(batch), "store": str(store)}
    preview = tool_payload(call_tool(energy_engine, "energy_backfill_collect", arguments))
    assert preview["mode"] == "dry-run" and preview["planned"]["field_writes"] == 2

    collected = tool_payload(
        call_tool(
            energy_engine,
            "energy_backfill_collect",
            {**arguments, "live": True, "delete_copies": True},
            env=destructive_env(),
        )
    )
    assert collected["applied"]["fields_written"] == 2 and collected["copies"]["deleted"] == 2
    rows = lib.conn.execute(
        "SELECT stable_id, value_json FROM track_fields WHERE field_name = 'energy' ORDER BY stable_id"
    ).fetchall()
    assert rows == [(sid("a"), "7"), (sid("b"), "3")]
    assert list(batch.glob("*.mp3")) == []

    done = tool_payload(call_tool(energy_engine, "energy_status", {}))
    assert done["with_mik_energy"] == 2 and done["without_mik_energy"]["needs_fresh_analysis"] == 0


def test_deleting_copies_is_gated_like_other_destructive_calls(energy_engine: Path, lib: Lib) -> None:
    arguments = {"batch_dir": str(lib.ingest / "mik-batch-x"), "store": "/nope", "live": True, "delete_copies": True}
    result = call_tool(energy_engine, "energy_backfill_collect", arguments, env={"OPENDJ_MCP_ENABLE_DESTRUCTIVE": ""})
    assert result.is_error and "destructive_blocked" in tool_text(result)


def test_an_engine_refusal_is_a_tool_error_carrying_its_code(energy_engine: Path, tmp_path: Path) -> None:
    arguments = {"batch_dir": str(tmp_path / "mik-batch-not-under-the-ingest-root"), "store": "/nope"}
    result = call_tool(energy_engine, "energy_backfill_collect", arguments)
    assert result.is_error and "not_a_batch_folder" in tool_text(result)
    over = call_tool(energy_engine, "energy_backfill_plan", {"limit": 100000})
    assert over.is_error


@pytest.mark.requirement("MIKBF-08")
def test_an_agent_shares_a_donor_to_its_duplicate(energy_engine: Path, lib: Lib) -> None:
    """if the share tool does not return the engine's share document, or a live call does not fill the duplicate, then broken."""
    lib.track("c", "Music/a.mp3", stored="/Users/old/c/a.mp3")  # the same file as row a
    lib.energy("a", 7)
    lib.series("a")
    dry = tool_payload(call_tool(energy_engine, "energy_backfill_share", {}))
    assert dry["mode"] == "dry-run" and dry["counts"]["rows_to_fill"] == 1
    assert dry["groups"] == [{"donors": [sid("a")], "energy": 7, "fills": [sid("c")], "conflicting": False}]
    live = tool_payload(call_tool(energy_engine, "energy_backfill_share", {"live": True}))
    assert live["applied"]["fields_written"] == 1 and live["applied"]["segment_tracks"] == 1
    again = tool_payload(call_tool(energy_engine, "energy_backfill_share", {"live": True}))
    assert again["counts"]["rows_to_fill"] == 0


def test_a_successful_engine_answer_that_is_not_json_is_a_tool_error(lib: Lib, tmp_path: Path) -> None:
    """if a 2xx engine answer that is not the JSON document becomes a successful tool result then broken."""
    from starlette.responses import PlainTextResponse

    state = lib.library.state_db
    app = create_app(backend=SqliteBackend(state), state_db_path=str(state), mount_frontend=False, enable_cors=False)
    _add_test_health_route(app, "test-boot")

    @app.middleware("http")
    async def corrupt_energy_answers(request, call_next):  # a broken proxy in front of the energy routes
        if request.url.path.startswith("/api/v1/energy"):
            return PlainTextResponse("<html>gateway page</html>", status_code=200)
        return await call_next(request)

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    server, thread = start_uvicorn_in_thread(
        uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener]
    )
    lock = tmp_path / ".engine.lock"
    lock.write_text(
        json.dumps({"pid": 4242, "role": "opendj-engine", "host": "127.0.0.1", "port": port, "boot_id": "test-boot"}),
        encoding="utf-8",
    )
    try:
        result = call_tool(lock, "energy_status", {})
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    assert result.is_error and "engine_bad_response" in tool_text(result)
