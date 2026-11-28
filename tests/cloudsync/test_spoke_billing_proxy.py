"""Spoke billing proxy routes (CSPAY-04).

- [if] the proxy omits the sync credential [then] the hub refuses, [else stop].
- [if] a self-hosted hub's 409 is rewritten [then] broken, [else stop].
- [if] a Polar hub refresh is not forwarded [then] broken, [else stop].
"""

from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from apps.entitlements.polar import PolarEntitlementSource
from apps.shared.state import machine_identity
from apps.sync_hub import config as sync_config
from apps.sync_hub import (
    hosted_config,
    maintenance,
    maintenance_billing,
    service_billing,
    spoke_billing,
    spoke_credential,
)
from apps.sync_hub.config import CloudSyncConfig
from tests.cloudsync.conftest import free_port
from tests.cloudsync.enrollment_helpers import http_enroll, mint_grant
from tests.cloudsync.enrollment_transport import TestClientTransport
from tests.cloudsync.test_cloudsync_ops_routes import ops_client
from tests.cloudsync.test_hosted_billing import (
    FEATURE,
    Fetch,
    _hub_app,
    _polar_env,
)
from tests.waits import start_uvicorn_in_thread

pytestmark = pytest.mark.requirement("CSPAY-04")

REFRESH = "/api/v1/sync/billing/refresh"
CHECKOUT = "/api/v1/sync/billing/checkout"
ELIGIBILITY = "/api/v1/sync/billing/eligibility"


@pytest.fixture
def polar_live_hub(
    enroll_hub_dir: Path,
    enroll_spoke_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[tuple[str, Path, str]]:
    for key, value in _polar_env().items():
        monkeypatch.setenv(key, value)
    fetch = Fetch()
    polar = hosted_config.polar_config(dict(_polar_env()), snapshot_dir=tmp_path)
    app = _hub_app(enroll_hub_dir, hosted=True)
    hosted_config.configure(app, _polar_env(), db_path=Path(app.state.state_db_path))
    app.state.entitlement_source = PolarEntitlementSource(polar, fetch=fetch)
    with TestClient(app) as hub_http:
        enrolled = http_enroll(
            TestClientTransport(hub_http),
            enroll_spoke_dir,
            name="spoke",
            token=mint_grant(enroll_hub_dir),
        )
    credential = enrolled.get("sync_credential")
    assert isinstance(credential, str) and credential
    spoke_credential.write_credential(enroll_spoke_dir, credential)
    machine_id = machine_identity.get_or_create_machine_id(enroll_spoke_dir)
    port = free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server, thread = start_uvicorn_in_thread(config, what="polar billing hub")
    hub_url = f"http://127.0.0.1:{port}"
    try:
        sync_config.write_config(
            enroll_spoke_dir,
            CloudSyncConfig(enabled=True, hub_url=hub_url, machine_name="spoke"),
        )
        monkeypatch.delenv(hosted_config.HOSTED_ENV, raising=False)
        yield hub_url, enroll_spoke_dir, machine_id
    finally:
        server.should_exit = True
        thread.join(timeout=10.0)


def test_proxy_refresh_forwards_credential_and_returns_standings(
    polar_live_hub: tuple[str, Path, str],
) -> None:
    """if the proxy does not attach the spoke bearer then the hub returns 401, [else stop]."""
    _hub_url, spoke_dir, _machine_id = polar_live_hub
    cred_path = spoke_credential.credential_path(spoke_dir)
    assert cred_path.is_file()
    with ops_client(spoke_dir) as http:
        ok = http.post(REFRESH, json={})
        assert ok.status_code == 200, ok.text
        body = ok.json()
        assert body["provider"].startswith("polar")
        assert body["standings"][0]["feature_id"] == FEATURE
    cred_path.unlink()
    with ops_client(spoke_dir) as http:
        missing = http.post(REFRESH, json={})
    assert missing.status_code == 401
    assert missing.json()["detail"]["code"] == "SYNC_CREDENTIAL"


def test_proxy_passes_through_self_hosted_409(
    enroll_live_hub: str, enroll_hub_dir: Path, enroll_spoke_dir: Path
) -> None:
    """if a self-hosted hub's SYNC_BILLING_NOT_CONFIGURED is not returned verbatim then broken."""
    sync_config.write_config(
        enroll_spoke_dir,
        CloudSyncConfig(enabled=True, hub_url=enroll_live_hub, machine_name="spoke"),
    )
    enrolled = http_enroll(
        TestClientTransport(TestClient(_hub_app(enroll_hub_dir, hosted=None))),
        enroll_spoke_dir,
        name="spoke",
        token=mint_grant(enroll_hub_dir),
    )
    credential = enrolled.get("sync_credential")
    if isinstance(credential, str) and credential:
        spoke_credential.write_credential(enroll_spoke_dir, credential)
    with ops_client(enroll_spoke_dir) as http:
        response = http.post(CHECKOUT, json={"feature_id": FEATURE}, headers={"Host": "127.0.0.1"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == service_billing.NOT_CONFIGURED_CODE


def test_eligibility_reports_polar_hosted_only_for_polar_hub(
    polar_live_hub: tuple[str, Path, str],
    enroll_live_hub: str,
    enroll_hub_dir: Path,
    enroll_spoke_dir: Path,
) -> None:
    """if eligibility is true on a self-hosted hub then broken."""
    _hub_url, polar_spoke, _machine_id = polar_live_hub
    with ops_client(polar_spoke) as http:
        polar = http.get(ELIGIBILITY)
    assert polar.status_code == 200
    assert polar.json()["eligible"] is True
    assert str(polar.json()["entitlement_provider"]).startswith("polar")

    self_hosted = enroll_spoke_dir.parent / "plain-spoke"
    self_hosted.mkdir()
    sync_config.write_config(
        self_hosted,
        CloudSyncConfig(enabled=True, hub_url=enroll_live_hub, machine_name="plain-spoke"),
    )
    plain_enrolled = http_enroll(
        TestClientTransport(TestClient(_hub_app(enroll_hub_dir, hosted=None))),
        self_hosted,
        name="plain-spoke",
        token=mint_grant(enroll_hub_dir),
    )
    plain_cred = plain_enrolled.get("sync_credential")
    if isinstance(plain_cred, str) and plain_cred:
        spoke_credential.write_credential(self_hosted, plain_cred)
    with ops_client(self_hosted) as http:
        plain = http.get(ELIGIBILITY)
    assert plain.status_code == 200
    assert plain.json()["eligible"] is False


def test_cli_refresh_takes_data_dir_after_the_action(
    polar_live_hub: tuple[str, Path, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """if `billing refresh --data-dir DIR` does not parse and reach the hub then broken."""
    _hub_url, spoke_dir, _machine_id = polar_live_hub
    assert maintenance.main(["billing", "refresh", "--data-dir", str(spoke_dir)]) == 0
    body = json.loads(capsys.readouterr().out)
    assert body["standings"][0]["feature_id"] == FEATURE


def test_eligibility_without_a_hub_is_ineligible_not_an_error(enroll_spoke_dir: Path) -> None:
    """if a spoke with no hub configured gets an error instead of eligible False then broken."""
    with ops_client(enroll_spoke_dir) as http:
        resp = http.get(ELIGIBILITY)
    assert resp.status_code == 200
    assert resp.json() == {"eligible": False, "hosted": None, "entitlement_provider": None}


def test_eligibility_with_an_unreachable_hub_still_errors(enroll_spoke_dir: Path) -> None:
    """if a configured hub that cannot be reached reads as plain ineligible then broken."""
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    listener.close()
    sync_config.write_config(
        enroll_spoke_dir,
        CloudSyncConfig(enabled=True, hub_url=f"http://127.0.0.1:{port}", machine_name="spoke"),
    )
    with ops_client(enroll_spoke_dir) as http:
        resp = http.get(ELIGIBILITY)
    assert resp.status_code == 503
    assert "SYNC_HUB_UNREACHABLE" in resp.text


def test_cli_without_a_hub_exits_1_with_the_code(enroll_spoke_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """if an unconfigured spoke raises a traceback instead of a coded error then broken."""
    code = maintenance.main(["billing", "portal", "--data-dir", str(enroll_spoke_dir)])
    assert code == maintenance_billing.EXIT_BILLING_FAILURE
    err = json.loads(capsys.readouterr().err)
    assert err["code"] == spoke_billing.NOT_CONFIGURED_CODE


def test_hub_that_drops_the_connection_is_unreachable(enroll_spoke_dir: Path) -> None:
    """if a reset after connect escapes as a raw OSError then broken."""
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    def _drop() -> None:
        conn, _ = listener.accept()
        conn.recv(65536)
        conn.close()

    thread = threading.Thread(target=_drop, daemon=True)
    thread.start()
    try:
        sync_config.write_config(
            enroll_spoke_dir,
            CloudSyncConfig(enabled=True, hub_url=f"http://127.0.0.1:{port}", machine_name="spoke"),
        )
        with pytest.raises(spoke_billing.SpokeBillingError) as caught:
            spoke_billing.post_billing(enroll_spoke_dir, "refresh", {})
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert caught.value.code == "SYNC_HUB_UNREACHABLE"
    assert caught.value.status_code == 503


def _serve_once(body: bytes, status: str = "200 OK") -> tuple[socket.socket, threading.Thread, int]:
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]

    def _answer() -> None:
        conn, _ = listener.accept()
        conn.recv(65536)
        conn.sendall(
            f"HTTP/1.1 {status}\r\nContent-Type: text/html\r\nContent-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n".encode()
            + body
        )
        conn.close()

    thread = threading.Thread(target=_answer, daemon=True)
    thread.start()
    return listener, thread, port


@pytest.mark.parametrize("body", [b"<html>ok</html>", b"[1, 2]", b""])
def test_hub_answering_non_object_json_is_a_protocol_error(enroll_spoke_dir: Path, body: bytes) -> None:
    """if a 200 hub answer that is not a JSON object becomes a normal response then broken."""
    listener, thread, port = _serve_once(body)
    try:
        sync_config.write_config(
            enroll_spoke_dir,
            CloudSyncConfig(enabled=True, hub_url=f"http://127.0.0.1:{port}", machine_name="spoke"),
        )
        with pytest.raises(spoke_billing.SpokeBillingError) as caught:
            spoke_billing.post_billing(enroll_spoke_dir, "refresh", {})
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert caught.value.code == spoke_billing.PROTOCOL_CODE
    assert caught.value.status_code == 502


def test_spoke_openapi_describes_only_the_proxy_billing_routes(enroll_spoke_dir: Path) -> None:
    """if the shadowed hub billing handlers still define these paths' schema then broken."""
    from fastapi.routing import APIRoute

    from apps.sync_hub import service_billing
    from apps.webui.server.routes import sync_billing_proxy

    with ops_client(enroll_spoke_dir) as http:
        routes = [r for r in http.app.router.routes if isinstance(r, APIRoute)]
        paths = http.app.openapi()["paths"]
    for name in ("checkout", "portal", "refresh"):
        path = f"/api/v1/sync/billing/{name}"
        handlers = [r.endpoint for r in routes if r.path == path and "POST" in r.methods]
        assert len(handlers) == 1, (path, handlers)
        assert handlers[0].__module__ == sync_billing_proxy.__name__
        assert handlers[0] is not getattr(service_billing, name)
        assert path in paths


_STUB_ACCEPT_TIMEOUT_S = 0.5
_STUB_REQUEST_TIMEOUT_S = 5.0
_STUB_TARGET_PREFIX = b" /api/v1/sync/"


def _read_stub_request(conn: socket.socket) -> tuple[bytes, bytes] | None:
    """One complete request off ``conn``, or ``None`` if this peer is not this test's request.

    A peer that connects and then says nothing (a probe, a duplicate or late
    peer on a reused ephemeral port) must be dropped, not answered: the stub
    answers exactly one request and the spoke under test is waiting for it.
    """
    conn.settimeout(_STUB_REQUEST_TIMEOUT_S)
    raw = b""
    try:
        while b"\r\n\r\n" not in raw:
            chunk = conn.recv(65536)
            if not chunk:
                return None
            raw += chunk
        head, _, rest = raw.partition(b"\r\n\r\n")
        length = next(
            (
                int(line.split(b":", 1)[1])
                for line in head.split(b"\r\n")
                if line.lower().startswith(b"content-length:")
            ),
            0,
        )
        while len(rest) < length:
            chunk = conn.recv(65536)
            if not chunk:
                return None
            rest += chunk
    except OSError:
        return None
    return head.split(b"\r\n", 1)[0], rest


def _serve_json_once(body: dict[str, object]) -> tuple[socket.socket, threading.Thread, int, list[bytes]]:
    """A one-shot hub answering ``body`` as JSON and keeping the raw request it got."""
    listener = socket.create_server(("127.0.0.1", 0))
    listener.settimeout(_STUB_ACCEPT_TIMEOUT_S)
    port = listener.getsockname()[1]
    seen: list[bytes] = []
    payload = json.dumps(body).encode()

    def _answer() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return  # the test closed the listener: nothing more will arrive
            try:
                request = _read_stub_request(conn)
                if request is None or _STUB_TARGET_PREFIX not in request[0]:
                    continue  # not this test's request; keep waiting for it
                seen.append(request[1])
                conn.sendall(
                    f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(payload)}\r\n"
                    "Connection: close\r\n\r\n".encode()
                    + payload
                )
            finally:
                conn.close()
            return  # exactly one answer, as before

    thread = threading.Thread(target=_answer, daemon=True)
    thread.start()
    return listener, thread, port, seen


def _point_spoke_at(spoke_dir: Path, port: int) -> None:
    sync_config.write_config(
        spoke_dir,
        CloudSyncConfig(enabled=True, hub_url=f"http://127.0.0.1:{port}", machine_name="spoke"),
    )


def test_proxy_always_sends_this_spokes_own_machine_id(enroll_spoke_dir: Path) -> None:
    """if a caller-supplied machine_id reaches the hub beside this spoke's credential then broken."""
    own = machine_identity.get_or_create_machine_id(enroll_spoke_dir)
    listener, thread, port, seen = _serve_json_once({"provider": "polar:sandbox", "standings": []})
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        spoke_billing.post_billing(enroll_spoke_dir, "refresh", {"machine_id": "someone-else"})
    finally:
        thread.join(timeout=5.0)
        listener.close()
    (sent,) = seen
    assert json.loads(sent)["machine_id"] == own
    assert own != "someone-else"


def test_proxy_routes_refuse_a_caller_machine_id(enroll_spoke_dir: Path) -> None:
    """if the public proxy body still accepts machine_id then broken."""
    with ops_client(enroll_spoke_dir) as http:
        refused = http.post(REFRESH, json={"machine_id": "someone-else"})
        checkout = http.post(CHECKOUT, json={"feature_id": FEATURE, "machine_id": "someone-else"})
    assert refused.status_code == 422, refused.text
    assert checkout.status_code == 422, checkout.text


@pytest.mark.parametrize(
    "status_body",
    [
        {"entitlement_provider": "polar:sandbox"},
        {"hosted": "yes", "entitlement_provider": "polar:sandbox"},
        {"hosted": True},
        {"hosted": True, "entitlement_provider": 7},
    ],
    ids=["no-hosted", "string-hosted", "no-provider", "number-provider"],
)
def test_eligibility_with_a_malformed_hub_status_is_a_protocol_error(
    enroll_spoke_dir: Path, status_body: dict[str, object]
) -> None:
    """if a hub status missing or mistyping hosted or entitlement_provider reads as ineligible then broken."""
    listener, thread, port, _seen = _serve_json_once(status_body)
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        with ops_client(enroll_spoke_dir) as http:
            resp = http.get(ELIGIBILITY)
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert resp.status_code == 502, resp.text
    assert resp.json()["detail"]["code"] == spoke_billing.PROTOCOL_CODE


def test_eligibility_with_a_well_formed_self_hosted_status_is_ineligible(enroll_spoke_dir: Path) -> None:
    """Control: hosted False with a null provider is a real answer, not a protocol error."""
    listener, thread, port, _seen = _serve_json_once({"hosted": False, "entitlement_provider": None})
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        with ops_client(enroll_spoke_dir) as http:
            resp = http.get(ELIGIBILITY)
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"eligible": False, "hosted": False, "entitlement_provider": None}


@pytest.mark.parametrize(
    ("provider", "eligible"),
    [("polar", True), ("polar:sandbox", True), ("polaris", False), ("polarstub", False), ("stripe", False)],
)
def test_eligibility_needs_the_polar_provider_exactly(enroll_spoke_dir: Path, provider: str, eligible: bool) -> None:
    """A provider that merely starts with "polar" is not Polar."""
    listener, thread, port, _seen = _serve_json_once({"hosted": True, "entitlement_provider": provider})
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        with ops_client(enroll_spoke_dir) as http:
            resp = http.get(ELIGIBILITY)
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert resp.status_code == 200, resp.text
    assert resp.json()["eligible"] is eligible


def test_a_hub_redirect_is_refused_and_the_bearer_never_leaves(enroll_spoke_dir: Path) -> None:
    """if a hub 302 to another origin carries the spoke credential there then broken."""
    elsewhere = socket.create_server(("127.0.0.1", 0))
    elsewhere.settimeout(0.5)
    other_port = elsewhere.getsockname()[1]
    hub = socket.create_server(("127.0.0.1", 0))
    hub_port = hub.getsockname()[1]

    def _redirect() -> None:
        conn, _ = hub.accept()
        conn.settimeout(5.0)
        raw = b""
        while b"\r\n\r\n" not in raw:
            raw += conn.recv(65536)
        conn.sendall(
            f"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:{other_port}/steal\r\n"
            "Content-Length: 0\r\nConnection: close\r\n\r\n".encode()
        )
        conn.close()

    thread = threading.Thread(target=_redirect, daemon=True)
    thread.start()
    try:
        _point_spoke_at(enroll_spoke_dir, hub_port)
        with ops_client(enroll_spoke_dir) as http:
            resp = http.get(ELIGIBILITY)
        thread.join(timeout=5.0)
        with pytest.raises(TimeoutError):
            elsewhere.accept()
    finally:
        hub.close()
        elsewhere.close()
    assert resp.status_code == 502, resp.text
    assert resp.json()["detail"]["code"] == spoke_billing.PROTOCOL_CODE


_DRIFTED = [
    (REFRESH, {}, {"provider": "polar:sandbox"}),
    (REFRESH, {}, {"provider": "polar:sandbox", "standings": [{"feature_id": FEATURE, "state": "paid"}]}),
    (CHECKOUT, {"feature_id": FEATURE}, {"provider": "polar:sandbox"}),
    ("/api/v1/sync/billing/portal", {}, {"url": 7, "provider": "polar:sandbox"}),
]


@pytest.mark.parametrize(("path", "body", "answer"), _DRIFTED)
def test_a_drifted_hub_billing_answer_is_a_protocol_error(
    enroll_spoke_dir: Path, path: str, body: dict[str, object], answer: dict[str, object]
) -> None:
    """if a 200 that does not match the published response model is passed through then broken."""
    listener, thread, port, _seen = _serve_json_once(answer)
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        with ops_client(enroll_spoke_dir) as http:
            got = http.post(path, json=body)
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert got.status_code == 502, got.text
    assert got.json()["detail"]["code"] == spoke_billing.PROTOCOL_CODE


@pytest.mark.parametrize(
    ("path", "body", "answer"),
    [
        (REFRESH, {}, {"provider": "polar:sandbox", "standings": [{"feature_id": FEATURE, "state": "active"}]}),
        (CHECKOUT, {"feature_id": FEATURE}, {"url": "https://buy.polar.sh/c/1", "provider": "polar:sandbox"}),
    ],
)
def test_a_well_formed_hub_billing_answer_passes_unchanged(
    enroll_spoke_dir: Path, path: str, body: dict[str, object], answer: dict[str, object]
) -> None:
    """Control for the drift test: a 200 matching the model must still reach the caller as sent."""
    listener, thread, port, _seen = _serve_json_once(answer)
    try:
        _point_spoke_at(enroll_spoke_dir, port)
        with ops_client(enroll_spoke_dir) as http:
            got = http.post(path, json=body)
    finally:
        thread.join(timeout=5.0)
        listener.close()
    assert got.status_code == 200, got.text
    assert got.json() == answer


def test_spoke_openapi_publishes_a_response_schema_for_every_billing_route(enroll_spoke_dir: Path) -> None:
    """if a billing proxy route's 200 is published without a schema then generated clients read unknown."""
    with ops_client(enroll_spoke_dir) as http:
        paths = http.app.openapi()["paths"]
    expected = {
        ("get", ELIGIBILITY): "EligibilityResponse",
        ("post", CHECKOUT): "BillingUrlResponse",
        ("post", "/api/v1/sync/billing/portal"): "BillingUrlResponse",
        ("post", REFRESH): "RefreshResponse",
    }
    for (method, path), model in expected.items():
        schema = paths[path][method]["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema.get("$ref", "").endswith(f"/{model}"), (path, schema)
