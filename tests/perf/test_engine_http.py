"""scripts/perf/engine_http.py against a REAL local HTTP server, no mocks.

The helpers were moved verbatim out of capture_boot_library.py and
capture_build_identity.py; these cases pin the behaviour both copies had, and
that the old private names in both modules are still the shared functions.
"""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from scripts.perf import capture_boot_library, capture_build_identity
from scripts.perf.engine_http import PROBE_TIMEOUT_S, http_json, probe_engine


@contextmanager
def _http_server(status: int, body: bytes) -> Iterator[str]:
    """Serve every GET with `status` and `body` on a free localhost port."""

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _closed_port_origin() -> str:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


def test_http_json_parses_a_200_json_body() -> None:
    """[if] the server answers 200 with JSON [then] (200, parsed) is returned."""
    with _http_server(200, b'{"ok": true}') as base:
        assert http_json("GET", f"{base}/x") == (200, {"ok": True})


def test_http_json_keeps_a_404_json_error_body_parsed() -> None:
    """[if] the server answers 404 with a JSON body [then] (404, parsed) is returned."""
    with _http_server(404, b'{"detail": "missing"}') as base:
        assert http_json("GET", f"{base}/x") == (404, {"detail": "missing"})


def test_http_json_keeps_a_404_non_json_error_body_as_raw_text() -> None:
    """[if] the server answers 404 with a non-JSON body [then] (404, raw_text) is returned."""
    with _http_server(404, b"not json at all") as base:
        assert http_json("GET", f"{base}/x") == (404, "not json at all")


def test_http_json_maps_a_refused_port_to_connection_error() -> None:
    """[if] nothing listens on the port [then] ConnectionError is raised."""
    with pytest.raises(ConnectionError):
        http_json("GET", f"{_closed_port_origin()}/x", timeout_s=2.0)


def test_probe_engine_reports_a_closed_port_as_unreachable() -> None:
    """[if] the engine port is closed [then] the reason names it unreachable."""
    reason = probe_engine(_closed_port_origin(), timeout_s=2.0)
    assert reason is not None
    assert reason.startswith("engine unreachable: ")


def test_probe_engine_reports_a_503_health() -> None:
    """[if] health answers 503 [then] the reason names the HTTP status."""
    with _http_server(503, b"") as base:
        assert probe_engine(base) == "engine health returned HTTP 503"


def test_probe_engine_returns_none_for_a_200_health() -> None:
    """[if] health answers 200 [then] there is no reason to withhold."""
    with _http_server(200, b'{"status": "ok"}') as base:
        assert probe_engine(f"{base}/") is None


@pytest.mark.parametrize("module", [capture_boot_library, capture_build_identity])
def test_old_private_names_are_the_shared_helpers(module: object) -> None:
    """[if] a capture module rebinds its own copy [then] the clone is back."""
    assert module._http_json is http_json  # type: ignore[attr-defined]
    assert module._probe_engine is probe_engine  # type: ignore[attr-defined]
    assert module._PROBE_TIMEOUT_S == PROBE_TIMEOUT_S  # type: ignore[attr-defined]
