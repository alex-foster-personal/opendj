"""Shared fixtures for ``tests/b2b_session``."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer

import pytest

from tests.b2b_session.booth_transfer_support import Lender, _handler


@pytest.fixture
def lender() -> Iterator[tuple[Lender, str]]:
    state = Lender(files={})
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(state))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield state, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
