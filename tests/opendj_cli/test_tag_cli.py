"""``opendj tag``: list, create, add and remove My Tags through the tag popover's routes.

A stub engine on a real socket records each request and answers with the
routes' documented shapes and refusals, so the tests see exactly what the
CLI sends.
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

from apps.opendj_cli import api_cli, tag_cli, taglist_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.origin import EngineNotRunning

CATALOG = [
    {"name": "warmup", "name_norm": "warmup", "type": "general", "color": None, "track_count": 12},
    {"name": "late night", "name_norm": "late night", "type": "mood", "color": "#223344", "track_count": 3},
]
WRITTEN = {"row": {"name": "late night", "type": "mood"}, "undo_id": "u-1"}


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

        do_GET = _answer
        do_POST = _answer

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


@pytest.mark.requirement("AGENT-15480")
def test_add_assigns_the_tag_to_the_tracks(engine: StubEngine) -> None:
    """[if] `opendj tag add warmup sidA sidB` runs [then] one POST mytags/assignments adds warmup to both tracks and the verb exits 0, [else stop]."""
    assert main(["tag", "add", "warmup", "sidA", "sidB"]) == 0

    assert engine.requests == [
        (
            "POST",
            "/api/v1/mytags/assignments",
            {"stable_ids": ["sidA", "sidB"], "add": ["warmup"], "remove": []},
            "opendj-cli",
        )
    ]


@pytest.mark.requirement("AGENT-15480")
def test_create_sends_name_and_type_and_list_prints_the_catalog(
    engine: StubEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `opendj tag create "late night" --type mood` and `opendj tag list --json` run [then] the create body is name and type and list prints the catalog tags unchanged, [else stop]."""
    assert main(["tag", "create", "late night", "--type", "mood"]) == 0
    assert engine.requests == [("POST", "/api/v1/mytags", {"name": "late night", "type": "mood"}, "opendj-cli")]
    capsys.readouterr()

    engine.body = {"tags": CATALOG}
    assert main(["tag", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == CATALOG
    assert engine.requests[-1][:2] == ("GET", "/api/v1/mytags/catalog")


@pytest.mark.requirement("AGENT-15480")
@pytest.mark.parametrize(("status", "code"), [(409, "CONFLICT"), (422, "VALIDATION")])
def test_a_refusal_exits_non_zero_with_the_code(
    engine: StubEngine, capsys: pytest.CaptureFixture[str], status: int, code: str
) -> None:
    """[if] the route answers 409 or 422 with a code [then] the verb exits non-zero naming that code and no traceback, [else stop]."""
    engine.status = status
    engine.body = {"detail": {"error": code, "message": "refused"}}

    assert main(["tag", "create", "warmup"]) != 0
    err = capsys.readouterr().err
    assert code in err
    assert "Traceback" not in err


@pytest.mark.requirement("AGENT-15480")
def test_no_engine_names_it_and_taglist_is_still_the_prep_list(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] no engine is running [then] tag exits non-zero with the engine-not-running line and taglist still goes to the Tag List, [else stop]."""

    def no_engine(environ: object = None, lock_path: object = None) -> None:
        raise EngineNotRunning("the engine is not running", Path("/nonexistent/.engine.lock"))

    monkeypatch.setattr(tag_cli, "resolve_backend_base_url", no_engine)
    assert main(["tag", "list"]) != 0
    err = capsys.readouterr().err
    assert "the engine is not running" in err
    assert "Traceback" not in err

    seen: list[list[str]] = []
    monkeypatch.setattr(taglist_cli, "run", lambda rest, **_: seen.append(list(rest)) or 0)
    assert main(["taglist", "list"]) == 0
    assert seen == [["list"]]
