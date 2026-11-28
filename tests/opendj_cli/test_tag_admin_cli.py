"""``opendj tag``: rename, retype, delete and suggest My Tags through the tag manager's routes (issue #15639).

A stub engine on a real socket records each request and answers with the
routes' documented shapes and refusals, so the tests see exactly what the
CLI sends.

[if] the tag admin verbs run [then] each sends one PATCH, DELETE or GET to /api/v1/mytags and a refusal exits non-zero with its code, [else stop].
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

from apps.opendj_cli import api_cli, tag_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.origin import EngineNotRunning

pytestmark = pytest.mark.requirement("AGENT-16058")

WRITTEN = {"row": {"name": "deep", "type": "genre"}, "undo_id": "u-2"}
SUGGESTIONS = [
    {"name": "warmup", "name_norm": "warmup", "type": "general", "color": None, "track_count": 12, "similar": False},
    {"name": "war", "name_norm": "war", "type": "mood", "color": None, "track_count": 1, "similar": True},
]


@dataclass
class StubEngine:
    status: int = 200
    body: Any = field(default_factory=lambda: WRITTEN)
    requests: list[tuple[str, str, Any, str | None]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            sent = json.loads(self.rfile.read(length)) if length else None
            stub.requests.append((self.command, self.path, sent, self.headers.get("X-Undo-Session")))
            payload = json.dumps(stub.body).encode()
            self.send_response(stub.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_PATCH = do_DELETE = _answer

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        tag_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def test_rename_with_merge_and_retype_patch_the_tag(engine: StubEngine) -> None:
    """[if] `opendj tag rename "deep house" deep --merge` and `opendj tag retype deep genre` run [then] the stub receives PATCH mytags/deep%20house {name: deep, merge: true} and PATCH mytags/deep {type: genre}, and each verb exits 0, [else stop]."""
    assert main(["tag", "rename", "deep house", "deep", "--merge"]) == 0
    assert main(["tag", "retype", "deep", "genre"]) == 0

    assert engine.requests == [
        ("PATCH", "/api/v1/mytags/deep%20house", {"name": "deep", "merge": True}, "opendj-cli"),
        ("PATCH", "/api/v1/mytags/deep", {"type": "genre"}, "opendj-cli"),
    ]


def test_delete_and_suggest_and_json_prints_the_suggestions(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj tag delete warmup` and `opendj --json tag suggest war --track sidA` run [then] the stub receives DELETE mytags/warmup and GET mytags/suggest?q=war&track_id=sidA, and --json prints the suggestions unchanged, [else stop]."""
    assert main(["tag", "delete", "warmup"]) == 0
    assert engine.requests == [("DELETE", "/api/v1/mytags/warmup", None, "opendj-cli")]
    capsys.readouterr()

    engine.body = {"suggestions": SUGGESTIONS}
    assert main(["--json", "tag", "suggest", "war", "--track", "sidA"]) == 0
    assert json.loads(capsys.readouterr().out) == SUGGESTIONS
    assert engine.requests[-1] == ("GET", "/api/v1/mytags/suggest?q=war&track_id=sidA", None, None)


@pytest.mark.parametrize(("status", "code"), [(404, "NOT_FOUND"), (409, "CONFLICT"), (422, "VALIDATION")])
def test_a_refusal_exits_non_zero_with_the_code_and_add_is_unchanged(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], status: int, code: str
) -> None:
    """[if] the route answers 404, 409 or 422 with a code [then] the verb exits non-zero naming that code and no traceback, and `opendj tag add` still posts the assignment, [else stop]."""
    engine.status = status
    engine.body = {"detail": {"error": code, "message": "refused"}}
    for argv in (
        ["tag", "rename", "warmup", "intro"],
        ["tag", "retype", "warmup", "mood"],
        ["tag", "delete", "warmup"],
    ):
        assert main(argv) != 0
        err = capsys.readouterr().err
        assert code in err
        assert "Traceback" not in err

    engine.status = 200
    engine.body = {"undo_id": "u-3"}
    assert main(["tag", "add", "warmup", "sidA"]) == 0
    assert engine.requests[-1] == (
        "POST",
        "/api/v1/mytags/assignments",
        {"stable_ids": ["sidA"], "add": ["warmup"], "remove": []},
        "opendj-cli",
    )


def test_no_engine_names_it(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no engine is running [then] each admin verb exits non-zero with the engine-not-running line and no traceback, [else stop]."""

    def no_engine(environ: object = None, lock_path: object = None) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(tag_cli, "resolve_backend_base_url", no_engine)
    for argv in (
        ["tag", "rename", "a", "b"],
        ["tag", "retype", "a", "mood"],
        ["tag", "delete", "a"],
        ["tag", "suggest"],
    ):
        assert main(argv) != 0
        err = capsys.readouterr().err
        assert "the engine is not running" in err
        assert "Traceback" not in err
