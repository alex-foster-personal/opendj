"""A track's comment set through ``opendj track comment`` and the MCP ``track_set_comment`` tool (LIBUX-56).

Both are the agent twins of the library's Comment cell editor. They run
against a real engine on a real socket over a real state.db, so the comment
goes through the same ``PATCH /api/v1/tracks/{id}`` the cell saves with.

Regression lines:
- if `track comment <id> set <text>` does not store the text as the user's comment then broken
- if the library index does not show the stored comment then broken
- if `track comment <id> clear` does not leave an empty comment then broken
- if a comment for an unknown track exits 0 or the MCP call succeeds then broken
- if the MCP tool and the CLI disagree on the stored value then broken

[if] the CLI or MCP comment write does not store, show, clear or refuse an unknown track as the library cell does [then] agents and the UI disagree on a track's comment, [else stop].
"""
from __future__ import annotations

import json
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from apps.opendj_cli import EXIT_FAILED, EXIT_OK, api_cli
from apps.opendj_cli.__main__ import main
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.opendj_cli.engine_fixtures import _add_test_health_route
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("LIBUX-56")

SID = "d" * 40
STAMP = "2026-11-05T00:00:00+00:00"


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[str, Path]]:
    """A real engine over a one-track library; yields (base URL, lock file)."""
    db_path = tmp_path / "state" / "state.db"
    db_path.parent.mkdir(parents=True)
    conn = state_db.open_rw(db_path)
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, file_path, created_at, updated_at) "
        "VALUES (?, 'inferred', 'comment song', '[\"Artist\"]', '/music/d.mp3', ?, ?)",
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
    server, thread = start_uvicorn_in_thread(uvicorn.Config(app, log_level="warning"), what="the engine", sockets=[listener])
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


def _cli(capsys: pytest.CaptureFixture[str], *argv: str, exit_code: int = EXIT_OK) -> dict:
    code = main(["track", *argv])
    captured = capsys.readouterr()
    assert code == exit_code, captured.err + captured.out
    return json.loads(captured.out)


def _shown_comment(base_url: str) -> str | None:
    """The comment the library index (the Cmd K bar's rows) shows for SID."""
    rows = httpx.get(f"{base_url}/api/v1/tracks/index", timeout=10).json()["items"]
    return next(row["comments"] for row in rows if row["stable_id"] == SID)


def test_cli_sets_then_clears_the_comment(engine: tuple[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    base_url, _lock = engine
    stored = _cli(capsys, "comment", SID, "set", "big room opener")
    assert stored["comments"] == "big room opener", "if `set` does not store the text then broken"
    assert stored["etag"], "if the answer carries no new ETag then broken"
    assert _shown_comment(base_url) == "big room opener", "if the index does not show the comment then broken"
    cleared = _cli(capsys, "comment", SID, "clear")
    assert cleared["comments"] == "", "if `clear` does not leave an empty comment then broken"
    assert _shown_comment(base_url) == "", "if the index still shows the old comment then broken"


def test_cli_refuses_an_unknown_track(engine: tuple[str, Path], capsys: pytest.CaptureFixture[str]) -> None:
    refused = _cli(capsys, "comment", "f" * 40, "set", "x", exit_code=EXIT_FAILED)
    assert refused["error"]["code"] == "track_not_found", "if an unknown track is not a named refusal then broken"


@pytest.mark.parametrize("argv", [["comment"], ["comment", SID], ["comment", SID, "set"], ["comment", SID, "wipe"]])
def test_malformed_comment_verbs_are_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["track", *argv]) == 1
    assert "opendj track comment" in capsys.readouterr().err


def test_mcp_tool_sets_the_same_comment(engine: tuple[str, Path]) -> None:
    from tests.opendj_cli.mcp_support import call_tool, tool_payload, tool_text

    base_url, lock = engine
    result = call_tool(lock, "track_set_comment", {"stable_id": SID, "comment": "warmup only"})
    assert result.is_error is not True, tool_text(result)
    assert tool_payload(result)["comments"] == "warmup only", "if the MCP tool does not store the comment then broken"
    assert _shown_comment(base_url) == "warmup only", "if the MCP and UI paths disagree then broken"
    missing = call_tool(lock, "track_set_comment", {"stable_id": "f" * 40, "comment": "x"})
    assert missing.is_error is True, "if a comment for an unknown track succeeds then broken"
    assert '"error": "track_not_found"' in tool_text(missing), "if the refusal does not name its code then broken"
