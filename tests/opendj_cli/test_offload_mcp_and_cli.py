"""Cloud offload through the MCP tools and the ``opendj offload`` CLI (OFFLOAD).

Both surfaces run against a real engine on a real socket, as an agent would
drive the app (UI tests drive it through these tools, never the ledger). The
object stores behind the engine are the in-memory doubles the live R2 test
checks against R2.

* [if] an agent offloads, polls, restores for 24 h and reads status through
  the MCP tools [then] each answer is the route's document and the file is
  gone then back, [else stop];
* [if] the engine refuses (unknown operation) [then] the tool is an error
  carrying the engine's code, never an empty result;
* [if] the CLI runs ``offload tracks --wait`` then ``restore --permanent
  --wait`` [then] it exits 0 and the file is back, local for good.

- [if] an agent drives offload through MCP or the CLI [then] it gets the route documents and the files move, [else stop].
"""

from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
import uvicorn

from apps.cloud.lock import FakeS3Client
from apps.cloud import offload_ledger as ledger
from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, offload_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.shared.state import sync_stamp
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.cloudsync.conftest import InMemoryAssetS3
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.opendj_cli.mcp_support import call_tool, tool_payload, tool_text
from tests.waits import start_uvicorn_in_thread, wait_for_external_state

pytestmark = pytest.mark.requirement("OFFLOAD-8598e")

SID = "e" * 40
BODY = b"agent-driven-offload-bytes" * 80


@pytest.fixture
def stores() -> tuple[InMemoryAssetS3, FakeS3Client]:
    return InMemoryAssetS3(), FakeS3Client()


@pytest.fixture
def offload_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stores) -> Iterator[tuple[Path, Path]]:
    """A real engine over a one-track library; yields (lock file, audio path)."""
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, f"dummy-{name.lower()}")
    audio = tmp_path / "music" / "agent.mp3"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(BODY)
    db_path = tmp_path / "data" / "state" / "state.db"
    conn = state_db.open_rw(db_path, apply_schema=True)
    machine = sync_stamp.ensure_local_machine(conn)
    now = sync_stamp.canonical_now()
    conn.execute(
        "INSERT INTO tracks(stable_id, stable_id_tier, title, file_path, created_at, updated_at) "
        "VALUES (?, 'inferred', 'agent song', ?, ?, ?)",
        (SID, str(audio), now, now),
    )
    conn.execute(
        "INSERT INTO track_locations(stable_id, machine_id, kind, role, file_path, available, "
        "created_at, updated_at) VALUES (?, ?, 'local', 'primary', ?, 1, ?, ?)",
        (SID, machine, str(audio), now, now),
    )
    conn.commit()
    conn.close()
    from apps.adapters.rekordbox import config as rb_config

    monkeypatch.setattr(rb_config, "STATE_DB", db_path)
    monkeypatch.setattr(rb_config, "DATA_DIR", db_path.parent.parent)
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(5)
    port = int(listener.getsockname()[1])
    app = create_app(
        backend=SqliteBackend(db_path), state_db_path=str(db_path), mount_frontend=False, enable_cors=False
    )
    app.state.cloud_offload_clients = lambda _cfg: stores
    app.state.stems_dir = tmp_path / "stems"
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
        yield lock, audio
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def _finished(lock: Path, op: dict) -> dict:
    result: dict = {}

    def done() -> bool:
        result.update(tool_payload(call_tool(lock, "offload_operation", {"op_id": op["op_id"]})))
        return result["state"] not in ("queued", "running")

    wait_for_external_state(done, what=f"offload operation {op['op_id']} ending")
    return result


def test_an_agent_offloads_and_restores_through_mcp(offload_engine) -> None:
    lock, audio = offload_engine
    started = tool_payload(call_tool(lock, "offload_tracks", {"stable_ids": [SID]}))
    done = _finished(lock, started)
    assert done["state"] == "done" and done["results"][SID]["state"] == "offloaded"
    assert done["bytes_done"] == len(BODY) == done["bytes_freed"]
    assert not audio.exists()

    status = tool_payload(call_tool(lock, "offload_status", {"stable_ids": [SID]}))
    assert status[SID]["state"] == "offloaded"

    restored = _finished(
        lock, tool_payload(call_tool(lock, "offload_restore", {"stable_ids": [SID], "mode": "temporary"}))
    )
    assert restored["results"][SID]["state"] == "temporary"
    assert audio.read_bytes() == BODY
    swept = _finished(lock, tool_payload(call_tool(lock, "offload_sweep", {"dry_run": True})))
    assert swept["report"]["reoffloaded"] == [] and audio.exists()


def test_an_unknown_operation_is_a_tool_error_with_the_engine_code(offload_engine) -> None:
    lock, _audio = offload_engine
    result = call_tool(lock, "offload_operation", {"op_id": "missing"})
    assert result.is_error is True
    assert "OPERATION_NOT_FOUND" in tool_text(result)


@pytest.mark.parametrize("mode", ["permanent", "temporary"])
@pytest.mark.requirement("NAV-16615")
def test_the_cli_offloads_and_restores(offload_engine, capsys, tmp_path, mode) -> None:
    """[if] CLI requests cloud-only then offline [then] bytes and storage state agree, [else stop]."""
    lock, audio = offload_engine

    def cli(*args):
        return main(["--json", "--lock", str(lock), "offload", *args])

    assert cli("tracks", SID, "--wait") == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out)["results"][SID]["state"] == "offloaded"
    assert not audio.exists()
    with state_db.connect_ro(tmp_path / "data" / "state" / "state.db") as conn:
        assert conn.execute("SELECT 1 FROM tracks WHERE stable_id = ?", (SID,)).fetchone()
        assert conn.execute("SELECT available FROM track_locations WHERE kind = 'local'").fetchone()[0] == 0
    flag = "--permanent" if mode == "permanent" else "--for-24h"
    expected = "local" if mode == "permanent" else "temporary"
    assert cli("restore", SID, flag, "--wait") == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out)["results"][SID]["state"] == expected
    assert audio.read_bytes() == BODY
    assert cli("status", SID) == EXIT_CONFIRMED
    state = json.loads(capsys.readouterr().out)[SID]
    assert state["state"] == expected
    if mode == "temporary":
        assert ledger.parse_iso(state["expires_at"]) - ledger.parse_iso(state["restored_at"]) == timedelta(hours=24)
        assert cli("restore", SID, "--permanent", "--wait") == EXIT_CONFIRMED
        capsys.readouterr()
        assert cli("status", SID) == EXIT_CONFIRMED
        state = json.loads(capsys.readouterr().out)[SID]
        assert state["state"] == "local"
    assert state["expires_at"] is None
    with state_db.connect_ro(tmp_path / "data" / "state" / "state.db") as conn:
        assert conn.execute("SELECT available FROM track_locations WHERE kind = 'local'").fetchone()[0] == 1


@pytest.mark.parametrize("action", ["offload", "temporary", "permanent"])
@pytest.mark.requirement("NAV-16615")
def test_cli_unknown_track_refuses_without_mutation(offload_engine, capsys, stores, tmp_path, monkeypatch, action):
    """[if] CLI receives an unknown id [then] TRACK_NOT_FOUND exits failure unchanged, [else stop]."""
    lock, audio = offload_engine
    missing = "unknown-track"
    db_path = tmp_path / "data" / "state" / "state.db"
    with state_db.connect_ro(db_path) as conn:
        before = [tuple(row) for row in conn.execute("SELECT * FROM track_locations")]

    def no_download(*_args, **_kwargs):
        pytest.fail("unknown track must not request a download")

    monkeypatch.setattr(stores[0], "download_to", no_download)
    args = (
        ["tracks", missing]
        if action == "offload"
        else ["restore", missing, "--for-24h" if action == "temporary" else "--permanent"]
    )
    assert offload_cli.run([*args, "--wait"], as_json=True, lock=lock) == EXIT_FAILED
    done = json.loads(capsys.readouterr().out)
    assert done["results"][missing]["error"] == "TRACK_NOT_FOUND"
    assert missing in done["results"][missing]["message"]
    with ledger.open_ledger(tmp_path / "data") as conn:
        assert ledger.get_track(conn, missing) is None
        assert ledger.files_for(conn, missing) == []
    with state_db.connect_ro(db_path) as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM track_locations")] == before
    assert audio.read_bytes() == BODY
    assert stores[0].put_calls == stores[0].head_calls == []
    assert offload_cli.run([*args, "--wait"], lock=lock) == EXIT_FAILED
    assert "TRACK_NOT_FOUND" in capsys.readouterr().out


@pytest.mark.requirement("NAV-16615")
def test_cli_gig_policy_refusal_preserves_local_bytes(offload_engine, capsys, tmp_path, stores):
    """[if] Gig posture refuses CLI offload [then] OFFLOAD_DEFERRED exits failure, [else stop]."""
    lock, audio = offload_engine
    (tmp_path / "data" / "state" / "ui-prefs.json").write_text('{"app_posture": "gig"}', encoding="utf-8", newline="\n")
    assert offload_cli.run(["tracks", SID, "--wait"], as_json=True, lock=lock) == EXIT_FAILED
    done = json.loads(capsys.readouterr().out)
    assert done["results"][SID]["error"] == "OFFLOAD_DEFERRED"
    assert "gig_posture" in done["results"][SID]["message"]
    assert audio.read_bytes() == BODY and stores[0].put_calls == []
    assert offload_cli.run(["status", SID], as_json=True, lock=lock) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out)[SID] is None


@pytest.mark.requirement("NAV-16615")
def test_cli_partial_batch_reports_success_and_refusal_but_exits_failure(offload_engine, capsys):
    """[if] one batch track is refused [then] CLI keeps all results and exits failure, [else stop]."""
    lock, audio = offload_engine
    assert offload_cli.run(["tracks", SID, "unknown-track", "--wait"], as_json=True, lock=lock) == EXIT_FAILED
    done = json.loads(capsys.readouterr().out)
    assert done["state"] == "done"
    assert done["results"][SID]["state"] == "offloaded"
    assert done["results"]["unknown-track"]["error"] == "TRACK_NOT_FOUND"
    assert not audio.exists()


@pytest.mark.requirement("NAV-16615")
def test_cli_without_wait_reports_acceptance_not_completion(offload_engine, capsys):
    """[if] CLI submits without waiting [then] accepted work exits success, [else stop]."""
    lock, _audio = offload_engine
    assert offload_cli.run(["tracks", "unknown-track"], as_json=True, lock=lock) == EXIT_CONFIRMED
    accepted = json.loads(capsys.readouterr().out)
    done = _finished(lock, accepted)
    assert done["results"]["unknown-track"]["error"] == "TRACK_NOT_FOUND"


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["restore", SID], "exactly one of --for-24h or --permanent"),
        (["playlist"], "exactly one id"),
        (["summary", SID], "takes no ids"),
    ],
)
def test_cli_usage_errors_never_reach_the_engine(argv, message, capsys) -> None:
    assert main(["--lock", str(Path("/nonexistent.lock")), "offload", *argv, "--json"]) == EXIT_FAILED
    assert message in capsys.readouterr().out + capsys.readouterr().err
