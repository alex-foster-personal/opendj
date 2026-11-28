"""``opendj set remove-entry``: twin of ``DELETE .../sets/{id}/entries/{position}``."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from apps.opendj_cli import api_cli, set_cli

UPDATED = {
    "id": 3,
    "playlist_id": "pl1",
    "name": "Main",
    "play_count": 0,
    "entries": [{"stable_id": "t-a", "position": 0}],
    "parts": [],
    "created_at": "2026-11-18T15:00:00Z",
    "updated_at": "2026-11-18T15:01:00Z",
    "runs": None,
}


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, str]]]:
    recorded: list[tuple[str, str]] = []

    class Answer(BaseHTTPRequestHandler):
        def do_DELETE(self) -> None:
            recorded.append((self.command, self.path))
            payload = json.dumps(UPDATED).encode()
            self.send_response(200)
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
        set_cli,
        "resolve_backend_base_url",
        lambda environ=None, lock_path=None: api_cli._BackendTarget(base_url=base_url),
    )
    try:
        yield recorded
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


@pytest.mark.requirement("SET-16223")
def test_remove_entry_issues_delete(engine: list[tuple[str, str]]) -> None:
    """[if] opendj set remove-entry runs [then] DELETE hits entries path, [else stop]."""
    code = set_cli.run(["remove-entry", "pl1", "3", "1"])
    assert code == 0
    assert engine == [("DELETE", "/api/v1/playlists/pl1/sets/3/entries/1")]
