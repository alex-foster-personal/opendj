"""Tests for :mod:`scripts.perf.cdp_wait` against an in-process fake CDP server.

The fake is a `websockets.sync.server` on 127.0.0.1 that answers the domain
enable command and then replays canned CDP frames, so no browser is involved.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from websockets.sync.server import serve

from scripts.perf.cdp_wait import wait_for_console, wait_for_event


@contextmanager
def _fake_cdp(frames: list[dict]) -> Iterator[str]:
    """Serve one page websocket that replays ``frames`` after the enable command."""

    def handler(ws) -> None:
        command = json.loads(ws.recv())
        ws.send(json.dumps({"id": command["id"], "result": {}}))
        for frame in frames:
            ws.send(json.dumps(frame))
        try:
            ws.recv()
        except Exception:  # noqa: BLE001 - client closed, nothing to do
            return

    with serve(handler, "127.0.0.1", 0) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.socket.getsockname()[1]
        try:
            yield f"ws://127.0.0.1:{port}/devtools/page/1"
        finally:
            server.shutdown()
            thread.join(timeout=5)


def _console(text: str) -> dict:
    return {
        "method": "Runtime.consoleAPICalled",
        "params": {"type": "log", "args": [{"type": "string", "value": text}]},
    }


def test_wait_for_event_returns_the_matching_params() -> None:
    """[if] two unrelated events arrive and then Page.loadEventFired [then] wait_for_event returns its params, [else stop]."""
    frames = [
        {"method": "Page.frameNavigated", "params": {"frame": {"id": "f"}}},
        {"method": "Network.requestWillBeSent", "params": {"requestId": "1"}},
        {"method": "Page.loadEventFired", "params": {"timestamp": 12.5}},
    ]
    with _fake_cdp(frames) as url:
        assert wait_for_event(url, "Page.loadEventFired", 2) == {"timestamp": 12.5}


def test_wait_for_console_returns_the_vite_line() -> None:
    """[if] a console call reads [vite] hot updated: /src/x.svelte [then] wait_for_console returns that text, [else stop]."""
    frames = [_console("unrelated"), _console("[vite] hot updated: /src/x.svelte")]
    with _fake_cdp(frames) as url:
        assert wait_for_console(url, "[vite] hot updated", 2) == "[vite] hot updated: /src/x.svelte"


def test_timeout_names_the_method_or_needle() -> None:
    """[if] nothing matching arrives within the timeout [then] TimeoutError names the method or needle, [else stop]."""
    with _fake_cdp([_console("unrelated")]) as url:
        with pytest.raises(TimeoutError, match="Page.loadEventFired"):
            wait_for_event(url, "Page.loadEventFired", 0.3)
    with _fake_cdp([_console("unrelated")]) as url:
        with pytest.raises(TimeoutError, match="hot updated"):
            wait_for_console(url, "[vite] hot updated", 0.3)
