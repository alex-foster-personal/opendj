"""The fake performance page survives a slow, 5xx, or dropped engine tick.

A real local HTTP server stands in for the engine's page routes without
abandoning a claimed order when publish, poll, or result POST misbehaves.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from apps.webui.server.routes.commands import ORDER_RESULT_DEADLINE_S
from tests.opendj_cli.conftest import PerformancePage
from tests.waits import LIVENESS_CHECK_S, ORDER_HANG_GUARD_S, THREAD_HANG_GUARD_S

ORDER = {"id": "order-1", "kind": "single", "payload": {"type": "master_mute", "muted": True}}
RESULT_PATH = "/api/v1/commands/order-1/result"
SLOW_POLL_S = 6.0


@dataclass
class SlowEngine:
    """An engine whose first order poll answers too late; the next one hands out ORDER."""

    base_url: str
    polls: int = 0
    puts: int = 0
    result_posts: int = 0
    served: bool = False
    slow_first_poll: bool = True
    first_poll_status: int = 200
    first_result_status: int = 200
    drop_first_put: bool = False
    result: threading.Event = field(default_factory=threading.Event)


class SlowEngineHTTPServer(ThreadingHTTPServer):
    state: SlowEngine
    lock: threading.Lock


def _hand_out_order_body(state: SlowEngine, lock: threading.Lock) -> object:
    with lock:
        hand_out = not state.served
        state.served = True
    return ORDER if hand_out else None


class SlowEngineHandler(BaseHTTPRequestHandler):
    def log_message(self, *_: object) -> None:
        pass

    @property
    def _state(self) -> SlowEngine:
        return self.server.state  # type: ignore[attr-defined]

    @property
    def _lock(self) -> threading.Lock:
        return self.server.lock  # type: ignore[attr-defined]

    def _send(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _drain(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def _respond_first_poll_not_slow(self, poll_status: int) -> None:
        if poll_status == 409:
            self._send(409, {"client_open": False})
        elif 500 <= poll_status < 600:
            self._send(poll_status, None)
        else:
            self._send(200, _hand_out_order_body(self._state, self._lock))

    def do_PUT(self) -> None:
        self._drain()
        with self._lock:
            self._state.puts += 1
            first_put = self._state.puts == 1 and self._state.drop_first_put
        if first_put:
            self.close_connection = True
            return
        self._send(202, {})

    def do_DELETE(self) -> None:
        self._send(200, {})

    def do_GET(self) -> None:
        with self._lock:
            self._state.polls += 1
            first = self._state.polls == 1
            slow = self._state.slow_first_poll
            poll_status = self._state.first_poll_status
        if first and slow:
            time.sleep(SLOW_POLL_S)
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self._send(200, None)
            return
        if first and not slow:
            self._respond_first_poll_not_slow(poll_status)
            return
        self._send(200, _hand_out_order_body(self._state, self._lock))

    def do_POST(self) -> None:
        self._drain()
        if self.path == RESULT_PATH:
            with self._lock:
                self._state.result_posts += 1
                first = self._state.result_posts == 1
                status = self._state.first_result_status if first else 200
            if status == 200:
                self._state.result.set()
            self._send(status, {})
            return
        self._send(200, {})


@pytest.fixture
def slow_engine() -> Iterator[SlowEngine]:
    state = SlowEngine(base_url="")
    lock = threading.Lock()
    server = SlowEngineHTTPServer(("127.0.0.1", 0), SlowEngineHandler)
    server.state = state
    server.lock = lock
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state.base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()


def _wait_for_order_result(page: PerformancePage, slow_engine: SlowEngine) -> None:
    started = time.monotonic()
    while not slow_engine.result.wait(timeout=LIVENESS_CHECK_S):
        assert page._thread is not None and page._thread.is_alive(), (
            f"DEAD: the page thread stopped ({page._crash!r})"
        )
        assert time.monotonic() - started < THREAD_HANG_GUARD_S, (
            f"HANG: no order result posted within {THREAD_HANG_GUARD_S}s, polls={slow_engine.polls}"
        )
    assert page._thread is not None and page._thread.is_alive()
    assert page.orders == [{"kind": "single", "payload": ORDER["payload"]}]


@pytest.mark.requirement("AGENT-11")
def test_a_timed_out_order_poll_does_not_kill_the_page(slow_engine: SlowEngine) -> None:
    """[if] an order poll times out [then] the page retries and serves the order, [else stop]."""
    page = PerformancePage(slow_engine.base_url)
    page.start()
    try:
        _wait_for_order_result(page, slow_engine)
    finally:
        page.stop()


@pytest.mark.requirement("AGENT-11")
def test_a_5xx_order_poll_does_not_kill_the_page(slow_engine: SlowEngine) -> None:
    """[if] an order poll returns 5xx [then] the page retries and serves the order, [else stop]."""
    slow_engine.slow_first_poll = False
    slow_engine.first_poll_status = 500
    page = PerformancePage(slow_engine.base_url)
    page.start()
    try:
        _wait_for_order_result(page, slow_engine)
    finally:
        page.stop()


@pytest.mark.requirement("AGENT-11")
def test_a_409_order_poll_unregisters_the_page(slow_engine: SlowEngine) -> None:
    """[if] an order poll returns 409 [then] the page unregisters and does not take ORDER, [else stop]."""
    slow_engine.slow_first_poll = False
    slow_engine.first_poll_status = 409
    page = PerformancePage(slow_engine.base_url)
    page.start()
    try:
        started = time.monotonic()
        while page.claims_polled() == 0 and page._registered:
            assert page._thread is not None and page._thread.is_alive(), (
                f"DEAD: the page thread stopped ({page._crash!r})"
            )
            assert time.monotonic() - started < THREAD_HANG_GUARD_S, (
                f"HANG: page did not finish 409 handling within {THREAD_HANG_GUARD_S}s"
            )
            time.sleep(LIVENESS_CHECK_S)
        assert page._registered is False
        assert page._thread is not None and page._thread.is_alive()
        assert not slow_engine.result.is_set()
    finally:
        page.stop()


@pytest.mark.requirement("AGENT-11")
def test_a_5xx_result_post_is_retried(slow_engine: SlowEngine) -> None:
    """[if] a result POST returns 5xx [then] the page retries until the order completes, [else stop]."""
    slow_engine.slow_first_poll = False
    slow_engine.first_result_status = 500
    page = PerformancePage(slow_engine.base_url)
    page.start()
    try:
        _wait_for_order_result(page, slow_engine)
    finally:
        page.stop()


@pytest.mark.requirement("AGENT-11")
def test_a_dropped_mirror_put_does_not_kill_the_page(slow_engine: SlowEngine) -> None:
    """[if] a mirror PUT drops the connection [then] the page retries and serves the order, [else stop]."""
    slow_engine.drop_first_put = True
    slow_engine.slow_first_poll = False
    page = PerformancePage(slow_engine.base_url)
    page.start()
    try:
        _wait_for_order_result(page, slow_engine)
    finally:
        page.stop()


@pytest.mark.requirement("AGENT-11")
def test_order_hang_guard_outlives_page_gone_deadline() -> None:
    """[if] ORDER_HANG_GUARD_S is pinned [then] it outlives ORDER_RESULT_DEADLINE_S, [else stop]."""
    assert ORDER_HANG_GUARD_S > ORDER_RESULT_DEADLINE_S
