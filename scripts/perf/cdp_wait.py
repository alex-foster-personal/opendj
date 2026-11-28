"""Synchronous Chrome DevTools Protocol waiter for one event or one console line.

The Electron dev timings (`window_loaded` from `Page.loadEventFired`) and the
HMR probe (Vite's `[vite] hot updated` console line) each need to block until
one thing happens on a page target. This is that client and nothing more: it
opens the page's websocket, enables the one domain it needs, and returns the
first match, or raises :class:`TimeoutError` naming what it waited for.
"""

from __future__ import annotations

import json
import time
import urllib.request

from websockets.sync.client import connect


def page_ws_url(cdp_origin: str) -> str:
    """The ``webSocketDebuggerUrl`` of the first ``page`` target at ``cdp_origin``."""
    with urllib.request.urlopen(f"{cdp_origin.rstrip('/')}/json/list", timeout=5) as resp:
        targets = json.load(resp)
    for target in targets:
        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
            return target["webSocketDebuggerUrl"]
    raise LookupError(f"no page target at {cdp_origin}")


def _wait(ws_url: str, domain: str, timeout_s: float, match, what: str):
    deadline = time.monotonic() + timeout_s
    with connect(ws_url, max_size=None) as ws:
        ws.send(json.dumps({"id": 1, "method": f"{domain}.enable"}))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                raw = ws.recv(timeout=remaining)
            except TimeoutError:
                break
            frame = json.loads(raw)
            if "method" not in frame:
                continue
            found = match(frame)
            if found is not None:
                return found
    raise TimeoutError(f"no {what} within {timeout_s}s on {ws_url}")


def wait_for_event(ws_url: str, method: str, timeout_s: float) -> dict:
    """Params of the first ``method`` event on the page, e.g. ``Page.loadEventFired``."""
    domain = method.split(".", 1)[0]
    return _wait(
        ws_url,
        domain,
        timeout_s,
        lambda frame: frame.get("params", {}) if frame["method"] == method else None,
        f"CDP event {method}",
    )


def _console_text(frame: dict) -> str | None:
    if frame["method"] != "Runtime.consoleAPICalled":
        return None
    parts = [str(arg.get("value", arg.get("description", ""))) for arg in frame.get("params", {}).get("args", [])]
    return " ".join(parts)


def wait_for_console(ws_url: str, needle: str, timeout_s: float) -> str:
    """Text of the first console call on the page that contains ``needle``."""

    def match(frame: dict) -> str | None:
        text = _console_text(frame)
        return text if text is not None and needle in text else None

    return _wait(ws_url, "Runtime", timeout_s, match, f"console line containing {needle!r}")
