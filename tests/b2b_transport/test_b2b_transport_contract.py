"""The B2B transport public contract and its delivery adapter.

[if] a consumer deep-imports transport [then] the module-surface gate fails, [else stop].
"""

from __future__ import annotations

import ast
import subprocess
import sys
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from apps.b2b_pairing.b2b_pairing import PairingError
from apps.b2b_sync.link_relay import LinkRelay, _transport_failure_message
from apps.b2b_transport import channel, internet_service
from apps.b2b_transport.channel import InternetChannel, LanChannel
from apps.b2b_transport.contract import (
    CONTRACT_VERSION,
    INTERNET_LABEL,
    ChannelIdentity,
    ChannelKind,
    ChannelResponse,
    ChannelTimeout,
    ChannelTransportError,
    InternetState,
    PairedChannel,
)
from apps.b2b_transport.contract.models import ChannelResponse as ModelChannelResponse
from apps.b2b_transport.contract.service import ChannelIdentity as ServiceChannelIdentity
from apps.b2b_transport.door import DoorAnswer, DoorRequest
from apps.b2b_transport.http import SealedChannelSession
from scripts.arch_contract_schema import declaration_problems

pytestmark = [pytest.mark.requirement("ARCH-16684")]

_REPO = Path(__file__).resolve().parents[2]
TOKEN = "contract-test-token"


def test_contract_is_versioned_closed_and_has_one_definition() -> None:
    assert CONTRACT_VERSION == "b2b_transport/1"
    assert ChannelKind is channel.ChannelKind
    assert INTERNET_LABEL is channel.INTERNET_LABEL
    assert InternetState is internet_service.InternetState
    assert ModelChannelResponse is ChannelResponse
    assert ChannelIdentity is ServiceChannelIdentity
    assert set(__import__("apps.b2b_transport.contract", fromlist=["__all__"]).__all__) == {
        "CONTRACT_VERSION",
        "INTERNET_LABEL",
        "ChannelIdentity",
        "ChannelKind",
        "ChannelResponse",
        "ChannelTimeout",
        "ChannelTransportError",
        "InternetState",
        "PairedChannel",
    }
    timeout = ChannelTimeout(read_s=2.0, connect_s=0.5)
    response = ChannelResponse(status_code=200, body=b"{}", text="{}")
    with pytest.raises((ValidationError, TypeError)):
        ChannelTimeout.model_validate({"read_s": 2.0, "connect_s": 0.5, "extra": 1})
    with pytest.raises((ValidationError, TypeError)):
        ChannelResponse.model_validate({"status_code": 200, "body": b"{}", "text": "{}", "extra": 1})
    with pytest.raises((ValidationError, TypeError)):
        timeout.read_s = 3.0  # type: ignore[misc]
    with pytest.raises((ValidationError, TypeError)):
        response.body = b"changed"  # type: ignore[misc]


def test_contract_declarations_and_import_are_pure() -> None:
    assert declaration_problems("b2b_transport") == []
    code = "import sys, apps.b2b_transport.contract\nprint('\\n'.join(sys.modules))"
    result = subprocess.run([sys.executable, "-c", code], cwd=_REPO, capture_output=True, text=True, check=True)
    loaded = set(result.stdout.splitlines())
    assert {line for line in loaded if line.startswith("apps")} <= {
        "apps",
        "apps.b2b_transport",
        "apps.b2b_transport.contract",
        "apps.b2b_transport.contract.models",
        "apps.b2b_transport.contract.service",
    }
    assert not any(
        module == "httpx"
        or module.startswith(
            (
                "httpx.",
                "apps.b2b_transport.channel",
                "apps.b2b_transport.http",
                "apps.b2b_transport.door",
                "apps.b2b_transport.datagram",
                "apps.b2b_transport.internet_service",
                "apps.b2b_transport.internet",
                "apps.b2b_pairing",
                "apps.ableton_link",
            )
        )
        for module in loaded
    )
    contract_dir = _REPO / "apps" / "b2b_transport" / "contract"
    for source in contract_dir.glob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert not any(name == "apps.ableton_link" or name.startswith("apps.ableton_link.") for name in names)
    assert not any(
        module.startswith(("apps.b2b_transport.channel", "apps.b2b_transport.http", "apps.ableton_link"))
        for module in loaded
    )


class _PostHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        size = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(size)
        status = 409 if self.path == "/status" else 200
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("x-seen-authorization", self.headers.get("authorization", ""))
        self.send_header("x-seen-content-type", self.headers.get("content-type", ""))
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture
def loopback_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PostHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_lan_adapter_preserves_real_response_and_satisfies_protocol(loopback_url: str) -> None:
    base_client = httpx.Client()
    clients: list[httpx.Client] = []

    def make_client() -> httpx.Client:
        client = httpx.Client()
        clients.append(client)
        return client

    session = SealedChannelSession(make_client)
    raw = LanChannel(loopback_url, TOKEN, base_client)
    assert isinstance(raw, ChannelIdentity)
    ordinary = raw.post("/ordinary", b"ordinary", timeout=2.0)
    assert ordinary.headers["x-seen-authorization"] == f"Bearer {TOKEN}"
    assert ordinary.headers["x-seen-content-type"] == "application/json"
    sealed = raw.post_sealed("/sealed", b'{"sealed":true}', timeout=2.0)
    assert sealed.headers["x-seen-authorization"] == ""
    assert sealed.headers["x-seen-content-type"] == "application/json"
    adapter = session.wrap(raw)
    assert isinstance(adapter, PairedChannel)
    assert isinstance(adapter, ChannelIdentity)
    response = adapter.post_sealed("/sealed", b'{"sealed":true}', ChannelTimeout(read_s=2.0, connect_s=0.5))
    assert (response.status_code, response.body, response.text) == (200, b'{"sealed":true}', '{"sealed":true}')
    assert clients and not clients[0].is_closed
    adapter.close()
    assert clients[0].is_closed
    base_client.close()


def test_lan_adapter_copies_non_200_status_and_translates_unreachable(loopback_url: str) -> None:
    base_client = httpx.Client()
    session = SealedChannelSession()
    adapter = session.wrap(LanChannel(loopback_url, TOKEN, base_client))
    response = adapter.post_sealed("/status", b"busy", ChannelTimeout(read_s=2.0, connect_s=0.5))
    assert (response.status_code, response.body, response.text) == (409, b"busy", "busy")
    adapter.close()
    base_client.close()

    endpoint = "http://127.0.0.1:1"
    original_client = httpx.Client()
    original_raw = LanChannel(endpoint, TOKEN, original_client)
    with pytest.raises(httpx.HTTPError) as original:
        original_raw.post_sealed("/sealed", b"x", httpx.Timeout(0.2, connect=0.2))
    original_client.close()

    unreachable_client = httpx.Client()
    unreachable = SealedChannelSession().wrap(LanChannel(endpoint, TOKEN, unreachable_client))
    with pytest.raises(ChannelTransportError) as caught:
        unreachable.post_sealed("/sealed", b"x", ChannelTimeout(read_s=0.2, connect_s=0.2))
    assert caught.value.original_error_type == type(original.value).__name__
    assert caught.value.message == str(original.value)
    assert isinstance(caught.value.__cause__, httpx.HTTPError)
    assert type(caught.value.__cause__).__name__ == caught.value.original_error_type
    assert str(caught.value.__cause__) == caught.value.message
    unreachable.close()
    unreachable_client.close()


class _Door:
    def __init__(self, answer: DoorAnswer | None = None, refusal: PairingError | None = None) -> None:
        self.answer = answer
        self.refusal = refusal
        self.sent: list[tuple[DoorRequest, float]] = []

    def __call__(self, request: DoorRequest, timeout: float) -> DoorAnswer:
        self.sent.append((request, timeout))
        if self.refusal is not None:
            raise self.refusal
        assert self.answer is not None
        return self.answer


def test_internet_adapter_preserves_body_timeout_and_pairing_refusal() -> None:
    door = _Door(DoorAnswer(202, "application/json", b'{"sealed":true}'))
    raw = InternetChannel(door, TOKEN)
    assert isinstance(raw, ChannelIdentity)
    base_client = httpx.Client()
    adapter = SealedChannelSession().wrap(raw)
    response = adapter.post_sealed("/sealed", b"frame", ChannelTimeout(read_s=4.5, connect_s=0.7))
    assert (response.status_code, response.body, response.text) == (202, b'{"sealed":true}', '{"sealed":true}')
    assert door.sent[0][1] == 4.5
    adapter.close()
    base_client.close()

    refusing = InternetChannel(_Door(refusal=PairingError("relay_unconfigured", "no relay", 503)), TOKEN)
    refusal_adapter = SealedChannelSession().wrap(refusing)
    with pytest.raises(PairingError):
        refusal_adapter.post_sealed("/sealed", b"frame", ChannelTimeout(read_s=1.0, connect_s=0.5))
    refusal_adapter.close()


class _RecordingClient:
    def __init__(self, closed: list[bool]) -> None:
        self.closed = closed

    def close(self) -> None:
        self.closed.append(True)


class _Raw:
    kind: ChannelKind = "lan"
    label = "test"
    token = TOKEN

    def __init__(self, clients: list[object], timeouts: list[httpx.Timeout] | None = None) -> None:
        self.clients = clients
        self.timeouts = [] if timeouts is None else timeouts
        self.bound_by_thread: list[tuple[int, object]] = []

    def bind(self, client: object) -> _Raw:
        self.clients.append(client)
        self.bound_by_thread.append((threading.get_ident(), client))
        return self

    def post_sealed(self, _path: str, _body: bytes, timeout: Any) -> httpx.Response:
        assert isinstance(timeout, httpx.Timeout)
        self.timeouts.append(timeout)
        return httpx.Response(200, content=b"{}")


def test_session_owns_distinct_reusable_thread_clients_and_reopens() -> None:
    closed: list[list[bool]] = []
    clients: list[object] = []

    def factory() -> _RecordingClient:
        state: list[bool] = []
        closed.append(state)
        return _RecordingClient(state)

    session = SealedChannelSession(factory)
    timeouts: list[httpx.Timeout] = []
    raw = _Raw(clients, timeouts)
    first = session.wrap(raw)
    first.post_sealed("/x", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
    session.wrap(raw).post_sealed("/x", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
    assert clients[0] is clients[1]
    assert timeouts[0].read == 1.0 and timeouts[0].connect == 0.5
    first.close()
    first.close()
    assert closed[0] == [True]
    session.wrap(raw).post_sealed("/x", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
    assert clients[2] is not clients[0]

    other_clients: list[object] = []
    other = SealedChannelSession(factory).wrap(_Raw(other_clients))
    other.post_sealed("/x", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
    assert other_clients[0] is not clients[2]
    other.close()


def test_relay_preserves_translated_transport_diagnostics() -> None:
    error = ChannelTransportError("ConnectError", "connection refused")
    assert _transport_failure_message("ping", error) == "ping: ConnectError: connection refused"
    assert _transport_failure_message("state", ValueError("bad JSON")) == "state: ValueError: bad JSON"


def test_shared_session_isolated_workers_switch_peers_and_close_independently() -> None:
    created: list[_RecordingClient] = []
    created_lock = threading.Lock()

    def factory() -> _RecordingClient:
        state: list[bool] = []
        client = _RecordingClient(state)
        with created_lock:
            created.append(client)
        return client

    session = SealedChannelSession(factory)
    first_peer, second_peer = _Raw([]), _Raw([])
    barrier = threading.Barrier(2)
    left_closed = threading.Event()
    errors: list[BaseException] = []

    def worker(is_left: bool) -> None:
        try:
            first = session.wrap(first_peer)
            second = session.wrap(second_peer)
            first.post_sealed("/first", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
            second.post_sealed("/second", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
            barrier.wait()
            if is_left:
                first.close()
                left_closed.set()
            else:
                assert left_closed.wait(2.0)
                second.post_sealed("/after-peer-close", b"", ChannelTimeout(read_s=1.0, connect_s=0.5))
                second.close()
        except BaseException as exc:  # noqa: BLE001 - report worker failures after join
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(is_left,)) for is_left in (True, False)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=2.0)
    assert not any(thread.is_alive() for thread in threads)
    assert not errors
    assert len(created) == 2
    by_thread: dict[int, list[object]] = {}
    for thread_id, client in first_peer.bound_by_thread + second_peer.bound_by_thread:
        by_thread.setdefault(thread_id, []).append(client)
    assert len(by_thread) == 2
    assert all(bound[0] is bound[1] for bound in by_thread.values())
    assert len({id(client) for client in by_thread.values() for client in client[:1]}) == 2
    assert all(client.closed == [True] for client in created)


def test_relay_worker_closes_the_last_adapter_after_becoming_unpaired() -> None:
    clients: list[object] = []
    closed_states: list[list[bool]] = []

    def factory() -> _RecordingClient:
        state: list[bool] = []
        closed_states.append(state)
        return _RecordingClient(state)

    session = SealedChannelSession(factory)
    raw = _Raw(clients)
    adapter = session.wrap(raw)
    peer_calls = 0
    unpaired = threading.Event()

    def peer() -> PairedChannel | None:
        nonlocal peer_calls
        peer_calls += 1
        if peer_calls == 1:
            return adapter
        unpaired.set()
        return None

    relay = LinkRelay(
        client=lambda: None,
        role=lambda: "following",
        peer=peer,
        verdict=lambda: ("multicast_blocked", "test"),
        enabled=lambda: True,
    )
    relay.engaged = True
    worker = threading.Thread(target=relay._ping_loop)
    worker.start()
    assert unpaired.wait(2.0)
    relay._stop.set()
    worker.join(timeout=2.0)
    assert not worker.is_alive()
    assert clients
    assert closed_states == [[True]]
