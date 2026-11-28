"""``opendj playlist new``, ``rename``, ``move`` and ``delete``: the sidebar's list and folder writes by name (issue #15888).

A stub engine on a real socket records each request and answers from a
script of the routes' documented shapes, so the tests see exactly what the
CLI sends, including the If-Match etag.

[if] the playlist admin verbs run [then] each sends the sidebar's route with the etag handled and a refusal exits non-zero with its code, [else stop].
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli import api_cli, playlist_admin_cli, playlist_cli, playlist_items_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.origin import EngineNotRunning

pytestmark = pytest.mark.requirement("AGENT-16073")

ROW = {"playlist_id": "p2", "name": "Late set", "items": [], "track_count": 0}
WRITTEN = {"row": {"id": "p9"}, "undo_id": "u-1"}


@dataclass
class Answer:
    status: int = 200
    body: Any = field(default_factory=dict)
    etag: str | None = None


@dataclass
class StubEngine:
    script: list[Answer] = field(default_factory=list)
    requests: list[tuple[str, str, Any, str | None]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length)) if length else None
            stub.requests.append((self.command, self.path, sent, self.headers.get("If-Match")))
            answer = stub.script.pop(0) if stub.script else Answer()
            payload = b"" if answer.status == 204 else json.dumps(answer.body).encode()
            self.send_response(answer.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            if answer.etag is not None:
                self.send_header("ETag", answer.etag)
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    target = api_cli._BackendTarget(base_url=base_url)
    for module in (playlist_admin_cli, playlist_items_cli, playlist_cli):
        monkeypatch.setattr(module, "resolve_backend_base_url", lambda environ=None, lock_path=None: target)
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _conflict(etag: str) -> Answer:
    return Answer(409, {"error": "conflict", "message": "stale", "current": ROW, "etag": etag}, etag)


def test_new_folder_creates_then_organizes_and_prints_the_id(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj playlist new Warmups --folder --parent p1` runs [then] the stub receives POST /api/v1/playlists {name} then PUT /api/v1/playlists/<new id>/organization {parent_id: p1, kind: folder}, and the verb prints the new id and exits 0, [else stop]."""
    engine.script = [Answer(201, {**ROW, "playlist_id": "p9", "name": "Warmups"}, "e-1"), Answer(200, WRITTEN)]

    assert main(["playlist", "new", "Warmups", "--folder", "--parent", "p1"]) == 0

    assert [request[:3] for request in engine.requests] == [
        ("POST", "/api/v1/playlists", {"name": "Warmups"}),
        ("PUT", "/api/v1/playlists/p9/organization", {"parent_id": "p1", "kind": "folder"}),
    ]
    assert "p9" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "method", "body"),
    [
        (["playlist", "rename", "p2", "Late set"], "PATCH", {"name": "Late set"}),
        (["playlist", "delete", "p2"], "DELETE", None),
    ],
)
def test_rename_and_delete_send_the_etag_and_retry_one_conflict(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], argv: list[str], method: str, body: Any
) -> None:
    """[if] `opendj playlist rename p2 "Late set"` or `opendj playlist delete p2` runs [then] the write carries If-Match, a 409 with a fresh ETag is retried once with it, and a second 409 exits non-zero with conflict, [else stop]."""
    done = Answer(204) if method == "DELETE" else Answer(200, ROW, "e-3")
    engine.script = [Answer(200, ROW, "e-1"), _conflict("e-2"), done]
    assert main(argv) == 0
    assert engine.requests == [
        ("GET", "/api/v1/playlists/p2", None, None),
        (method, "/api/v1/playlists/p2", body, "e-1"),
        (method, "/api/v1/playlists/p2", body, "e-2"),
    ]
    capsys.readouterr()

    engine.requests.clear()
    engine.script = [Answer(200, ROW, "e-1"), _conflict("e-2"), _conflict("e-3")]
    assert main(argv) != 0
    assert "conflict" in capsys.readouterr().err
    assert len(engine.requests) == 3


@pytest.mark.parametrize(
    ("argv", "answer", "code"),
    [
        (
            ["playlist", "delete", "p2"],
            Answer(423, {"detail": {"error": "library_locked", "scope": "delete", "message": "locked"}}),
            "library_locked",
        ),
        (["playlist", "move", "p2", "--root"], Answer(404, {"error": "not_found", "message": "no p2"}), "not_found"),
    ],
)
def test_a_refusal_exits_non_zero_with_the_code_and_add_is_unchanged(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], argv: list[str], answer: Answer, code: str
) -> None:
    """[if] the route answers 423 Library Protection or 404 [then] the verb exits non-zero naming the code and no traceback, and `opendj playlist add` and `save-order` still send their calls, [else stop]."""
    engine.script = [Answer(200, ROW, "e-1"), answer] if argv[1] == "delete" else [answer]
    assert main(argv) != 0
    err = capsys.readouterr().err
    assert code in err
    assert "Traceback" not in err

    engine.requests.clear()
    engine.script = [Answer(200, {**ROW, "added": []})]
    assert main(["playlist", "add", "p2", "sidA"]) == 0
    engine.script = [Answer(200, ROW, "e-5"), Answer(200, ROW, "e-6")]
    assert playlist_cli.run(["save-order", "p2", "--ids", "i1"]) == 0
    assert [request[:2] for request in engine.requests] == [
        ("POST", "/api/v1/playlists/p2/items:add"),
        ("GET", "/api/v1/playlists/p2"),
        ("POST", "/api/v1/playlists/p2/items:save-order"),
    ]


def test_no_engine_names_it(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no engine is running [then] each admin verb exits non-zero with the engine-not-running line and no traceback, [else stop]."""

    def no_engine(environ: object = None, lock_path: object = None) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(playlist_admin_cli, "resolve_backend_base_url", no_engine)
    for argv in (["new", "x"], ["rename", "p2", "y"], ["move", "p2", "--root"], ["delete", "p2"]):
        assert main(["playlist", *argv]) != 0
        err = capsys.readouterr().err
        assert "the engine is not running" in err
        assert "Traceback" not in err


def test_move_sends_the_parent_and_index(engine: StubEngine) -> None:
    """[if] `opendj playlist move p2 --parent p1 --index 3` runs [then] the stub receives PUT /api/v1/playlists/p2/organization {parent_id: p1, sort_index: 3}, [else stop]."""
    engine.script = [Answer(200, WRITTEN)]
    assert main(["playlist", "move", "p2", "--parent", "p1", "--index", "3"]) == 0
    assert engine.requests == [("PUT", "/api/v1/playlists/p2/organization", {"parent_id": "p1", "sort_index": 3}, None)]
