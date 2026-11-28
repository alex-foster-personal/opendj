"""``opendj notes`` and MCP set_notes_* against a stub engine on a real socket (SETNOTE-16252).

[if] a pad verb runs [then] one PUT /api/v1/set-notes-pad with source agent carries exactly its fields, [else stop].
[if] notes put runs on a saved note [then] the PUT carries the note's rev and geometry, [else stop].
[if] a size is under the pad minimum or a number is not whole [then] exit 1 and nothing is sent, [else stop].
[if] notes toggle or set_notes_pad_toggle runs on a reported pad [then] one PUT flips open; before the window reported, nothing is sent, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli import api_cli, mcp_set_notes_tools, notes_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("SETNOTE-16252")

PAD = {
    "open": True,
    "scope": "playlist:42",
    "x": 10,
    "y": 20,
    "w": 500,
    "h": 400,
    "dark": False,
    "reported_by_ui": True,
    "updated_at": "2026-11-18T19:00:00Z",
}
NOTE = {
    "scope": "playlist:42",
    "body_md": "old",
    "x": 1,
    "y": 2,
    "w": 300,
    "h": 200,
    "visible": True,
    "rev": 3,
    "updated_at": "2026-11-18T19:00:00Z",
}


@dataclass
class StubEngine:
    note: dict[str, Any] | None = field(default_factory=lambda: dict(NOTE))
    pad: dict[str, Any] = field(default_factory=lambda: dict(PAD))
    put_status: int = 200
    requests: list[tuple[str, str, Any]] = field(default_factory=list)


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[StubEngine]:
    stub = StubEngine()

    class Answer(BaseHTTPRequestHandler):
        def _send(self, status: int, body: Any) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            stub.requests.append(("GET", self.path, None))
            if self.path == "/api/v1/set-notes-pad":
                self._send(200, stub.pad)
            elif stub.note is None:
                self._send(404, {"detail": {"error": "not_found"}})
            else:
                self._send(200, stub.note)

        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length))
            stub.requests.append(("PUT", self.path, body))
            if stub.put_status != 200:
                self._send(stub.put_status, {"detail": {"error": "stale_rev", "message": "current_rev 4"}})
            elif self.path == "/api/v1/set-notes-pad":
                self._send(200, stub.pad | {k: v for k, v in body.items() if k != "source"})
            else:
                self._send(200, NOTE | {"body_md": body["body_md"], "rev": body["base_rev"] + 1})

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(
        notes_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _tool(name: str, arguments: dict[str, Any]) -> Any:
    server = MCPServer("set-notes-test")
    mcp_set_notes_tools.register_set_notes_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    result = asyncio.run(server.call_tool(name, arguments))
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


@pytest.mark.parametrize(
    ("argv", "body"),
    [
        (["notes", "show", "playlist:42"], {"open": True, "scope": "playlist:42", "source": "agent"}),
        (["notes", "show"], {"open": True, "source": "agent"}),
        (["notes", "hide"], {"open": False, "source": "agent"}),
        (["notes", "size", "500", "400"], {"w": 500, "h": 400, "source": "agent"}),
        (["notes", "move", "40", "60"], {"x": 40, "y": 60, "source": "agent"}),
    ],
)
def test_pad_verbs_put_their_fields(engine: StubEngine, argv: list[str], body: dict[str, Any]) -> None:
    """[if] a pad verb runs [then] exactly one pad PUT carries its fields, [else stop]."""
    assert main(argv) == 0
    assert engine.requests == [("PUT", "/api/v1/set-notes-pad", body)]


@pytest.mark.parametrize(
    "argv", [["notes", "size", "100", "400"], ["notes", "size", "500", "x"], ["notes", "move", "1"], ["notes", "bogus"]]
)
def test_bad_pad_usage_sends_nothing(engine: StubEngine, argv: list[str]) -> None:
    """[if] a size is under 220 x 160, a number is not whole, or the verb is wrong [then] exit 1 with no request, [else stop]."""
    assert main(argv) == 1
    assert engine.requests == []


def test_put_keeps_rev_and_geometry(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] notes put playlist:42 --text runs on a note at rev 3 [then] the PUT carries base_rev 3 and its x/y/w/h, [else stop]."""
    assert main(["notes", "put", "playlist:42", "--text", "# Hour"]) == 0
    assert engine.requests[-1] == (
        "PUT",
        "/api/v1/set-notes/playlist:42",
        {"x": 1, "y": 2, "w": 300, "h": 200, "visible": True, "body_md": "# Hour", "base_rev": 3},
    )
    assert "saved playlist:42 at rev 4" in capsys.readouterr().out


def test_put_from_a_file_creates_an_unsaved_scope(engine: StubEngine, tmp_path: Path) -> None:
    """[if] the scope has no note yet [then] put --file sends base_rev 0 with the file's markdown, [else stop]."""
    engine.note = None
    note = tmp_path / "n.md"
    note.write_text("from file", encoding="utf-8")
    assert main(["notes", "put", "scratch", "--file", str(note)]) == 0
    assert engine.requests[-1][2]["base_rev"] == 0 and engine.requests[-1][2]["body_md"] == "from file"


def test_get_defaults_to_the_shown_scope(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] notes get runs with no scope [then] it reads the pad's scope then that note, [else stop]."""
    assert main(["notes", "get"]) == 0
    assert [r[1] for r in engine.requests] == ["/api/v1/set-notes-pad", "/api/v1/set-notes/playlist:42"]
    assert capsys.readouterr().out.strip() == "old"


def test_stale_rev_fails_the_verb_and_the_tool(engine: StubEngine) -> None:
    """[if] the note PUT answers 409 [then] the verb exits 1 and the tool raises, [else stop]."""
    engine.put_status = 409
    assert main(["notes", "put", "playlist:42", "--text", "x"]) == 1
    with pytest.raises(ToolError, match="stale_rev"):
        _tool("set_notes_put", {"scope": "playlist:42", "body_md": "x"})


def test_mcp_pad_and_notes_tools(engine: StubEngine) -> None:
    """[if] set_notes_pad(open, w, h), set_notes_pad() and set_notes_get run [then] they make the matching calls, [else stop]."""
    shown = _tool("set_notes_pad", {"open": True, "w": 600, "h": 300})
    assert shown["w"] == 600
    _tool("set_notes_pad", {})
    assert _tool("set_notes_get", {"scope": "playlist:42"})["body_md"] == "old"
    assert engine.requests == [
        ("PUT", "/api/v1/set-notes-pad", {"open": True, "w": 600, "h": 300, "source": "agent"}),
        ("GET", "/api/v1/set-notes-pad", None),
        ("GET", "/api/v1/set-notes/playlist:42", None),
    ]


@pytest.mark.requirement("SETNOTE-17115")
@pytest.mark.parametrize("was_open", [True, False])
def test_toggle_flips_a_reported_pad(engine: StubEngine, was_open: bool) -> None:
    """[if] notes toggle runs on a reported pad [then] it reads the pad, then one PUT carries the opposite open, [else stop]."""
    engine.pad["open"] = was_open
    assert main(["notes", "toggle"]) == 0
    assert engine.requests == [
        ("GET", "/api/v1/set-notes-pad", None),
        ("PUT", "/api/v1/set-notes-pad", {"open": not was_open, "source": "agent"}),
    ]


@pytest.mark.requirement("SETNOTE-17115")
def test_toggle_refuses_before_the_window_reported(engine: StubEngine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the window has not reported the pad [then] notes toggle and the tool refuse with no PUT, [else stop]."""
    engine.pad["reported_by_ui"] = False
    assert main(["notes", "toggle"]) == 1
    assert "has not reported the pad" in capsys.readouterr().err
    with pytest.raises(ToolError, match="pad_not_reported"):
        _tool("set_notes_pad_toggle", {})
    assert [method for method, _, _ in engine.requests] == ["GET", "GET"]


@pytest.mark.requirement("SETNOTE-17115")
def test_mcp_toggle_closes_an_open_pad(engine: StubEngine) -> None:
    """[if] set_notes_pad_toggle runs on an open, reported pad [then] it answers the pad closed, [else stop]."""
    assert _tool("set_notes_pad_toggle", {})["open"] is False
    assert engine.requests[-1] == ("PUT", "/api/v1/set-notes-pad", {"open": False, "source": "agent"})
