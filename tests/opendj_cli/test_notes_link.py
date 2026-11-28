"""``opendj notes link`` and MCP ``set_notes_link``: the note's track chip from a stable_id (SETNOTE-16258).

[if] a known stable_id is linked [then] the answer is [[track:ID|Artist - Title]] from the library, [else stop].
[if] a stem is asked [then] the answer is [[stem:ID:STEM|Artist - Title]], [else stop].
[if] the id is unknown or not a stable id [then] the verb exits 1 and the tool raises, with no chip, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from apps.opendj_cli import api_cli, mcp_set_notes_tools, notes_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.mcp_sdk import MCPServer, ToolError
from apps.opendj_cli.mcp_server import _engine_not_running, _tool_error

pytestmark = pytest.mark.requirement("SETNOTE-16258")

TRACKS = {
    "sid-1": {"stable_id": "sid-1", "artist": "Bicep", "title": "Glue [Extended]"},
    "sid-2": {"stable_id": "sid-2", "artist": None, "title": None},
}


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    paths: list[str] = []

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            paths.append(self.path)
            track = TRACKS.get(self.path.rsplit("/", 1)[-1])
            status, body = (200, track) if track else (404, {"detail": "not found"})
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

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
        yield paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def _tool(arguments: dict[str, Any]) -> Any:
    server = MCPServer("set-notes-link-test")
    mcp_set_notes_tools.register_set_notes_tools(
        server, lock_path=lambda: None, tool_error=_tool_error, engine_not_running=_engine_not_running
    )
    result = asyncio.run(server.call_tool("set_notes_link", arguments))
    if isinstance(result, tuple):
        return result[1].get("result", result[1])
    return getattr(result, "structured_content", result)


def test_link_reads_the_library_label(engine: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """[if] sid-1 is linked [then] it prints the chip with the current artist and title, a ] made a space, [else stop]."""
    assert main(["notes", "link", "sid-1"]) == 0
    assert capsys.readouterr().out.strip() == "[[track:sid-1|Bicep - Glue [Extended ]]"
    assert engine == ["/api/v1/tracks/sid-1"]


def test_stem_link_and_untitled_track(engine: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a stem link is asked, and a track has no artist or title [then] the stem form and the id as label, [else stop]."""
    assert main(["notes", "link", "sid-1", "--stem", "vocals"]) == 0
    assert main(["notes", "link", "sid-2"]) == 0
    assert capsys.readouterr().out.split() == [
        "[[stem:sid-1:vocals|Bicep",
        "-",
        "Glue",
        "[Extended",
        "]]",
        "[[track:sid-2|sid-2]]",
    ]


@pytest.mark.parametrize(
    "argv", [["notes", "link", "nope"], ["notes", "link", "a|b"], ["notes", "link", "sid-1", "--stem", "Vox"]]
)
def test_unknown_or_malformed_ids_fail(engine: list[str], argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the id is unknown or malformed, or the stem is not lower-case [then] exit 1 and no chip is printed, [else stop]."""
    assert main(argv) == 1
    assert "[[" not in capsys.readouterr().out


def test_mcp_link_and_refusal(engine: list[str]) -> None:
    """[if] set_notes_link runs for sid-1 and for an unknown id [then] it returns the chip, then raises unknown_track, [else stop]."""
    assert _tool({"stable_id": "sid-1"})["link"] == "[[track:sid-1|Bicep - Glue [Extended ]]"
    with pytest.raises(ToolError, match="unknown_track"):
        _tool({"stable_id": "nope"})
