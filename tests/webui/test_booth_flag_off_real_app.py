"""B2BBOOTH-114: on the real engine the shared booth is off by default and unreachable while off.

Built with the engine's own composition root (``apps.engine_core.app.create_app`` over a temp data
dir, the way the packaged app and ``python -m apps.engine_core serve`` build it): no stubbed module,
no in-memory backend. The per-route test (private-path-redacted) pins a hand-written
route list on a bare app; this one walks every ``/api/v1/b2b/booth`` route the engine mounts, so a
route added later cannot escape the gate by being left off a list. The environment is only set the
way an operator sets it (data dir, library mode); nothing is monkeypatched by attribute.

- [if] the engine resolves ``b2b.shared_booth`` on with no flags file [then] fail
- [if] any mounted /api/v1/b2b/booth HTTP route answers anything but 403 shared_booth_off with the booth flag off [then] fail
- [if] the booth stream accepts a WebSocket with the booth flag off [then] fail
- [if] hitting the booth routes while off builds a booth or hands one to the partner door [then] fail
- [if] the paired partner's authenticated /b2b-booth/ops or /ctl POST answers anything but 404 booth_off while off [then] fail
- [if] the walk finds fewer than the known booth routes, or the flag-on control sees a 404 or shared_booth_off [then] fail, [else stop].
"""

from __future__ import annotations

import json
import secrets
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from apps.b2b_pairing.b2b_pairing import PAIRING_FILE, PairingRecord, save_record
from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig
from apps.webui.server.routes import b2b_booth

pytestmark = [pytest.mark.requirement("B2BBOOTH-114")]

BOOTH_PREFIX = "/api/v1/b2b/booth"
#: Routes that exist on af--b2b-link today; the walk must find at least these (a positive control).
KNOWN_ROUTES = {
    ("GET", ""),
    ("DELETE", ""),
    ("POST", "/open"),
    ("POST", "/intent"),
    ("PUT", "/settings"),
    ("POST", "/position"),
    ("GET", "/log"),
    ("POST", "/quality"),
    ("GET", "/quality"),
    ("DELETE", "/quality"),
    ("GET", "/transfer"),
    ("GET", "/describe/{stable_id}"),
}


PARTNER_LANES = ("/b2b-booth/ops", "/b2b-booth/ctl")


# ---------------------------------------------------------------- helpers


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _seed_saved_pairing(data_dir: Path) -> tuple[int, str]:
    """A pairing saved by an earlier session (what a reboot finds): the engine's boot restore reopens
    its LAN door on the saved port with the saved token. Written with the pairing's own writer."""
    door_port, token = _free_port(), secrets.token_hex(16)
    save_record(
        data_dir / "state" / PAIRING_FILE,
        PairingRecord(
            peer_device_id="partner-device",
            peer_label="Partner",
            peer_host="127.0.0.1",
            peer_door_port=9,
            token=token,
            door_port=door_port,
            paired_at="2026-10-20T00:00:00Z",
            role="inviter",
        ),
    )
    return door_port, token


def _door_post(door_port: int, lane: str, token: str) -> httpx.Response:
    return httpx.post(
        f"http://127.0.0.1:{door_port}{lane}",
        content=b"{}",
        timeout=5.0,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )


def _engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flags: dict[str, bool] | None) -> FastAPI:
    """The real engine over a fresh data dir; ``flags`` is written as the data dir's own
    ``feature-flags.json`` (the user-override file), or absent for the declared defaults."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    for name in ("MDT_FEATURE_FLAGS_FILE", "MDT_BUILD_PROFILE"):
        monkeypatch.delenv(name, raising=False)  # an operator's override would outrank the data dir file
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    if flags is not None:
        (data_dir / "feature-flags.json").write_text(json.dumps(flags), encoding="utf-8", newline="\n")
    return create_app(EngineConfig(data_dir=data_dir))


def _booth_http_routes(app: FastAPI) -> set[tuple[str, str]]:
    return {
        (method, route.path.removeprefix(BOOTH_PREFIX))
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(BOOTH_PREFIX)
        for method in route.methods - {"HEAD", "OPTIONS"}
    }


def _booth_ws_routes(app: FastAPI) -> set[str]:
    return {r.path for r in app.routes if isinstance(r, APIWebSocketRoute) and r.path.startswith(BOOTH_PREFIX)}


def _request(client: TestClient, method: str, path: str):
    return client.request(method, BOOTH_PREFIX + path.replace("{stable_id}", "track-x"), json={})


@pytest.fixture
def booth_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[FastAPI, TestClient]]:
    """Link on (pairing works), the booth flag turned off in the data dir file (B2BBOOTH-16198: it is
    on by default, so the off switch is what this file proves)."""
    app = _engine(tmp_path, monkeypatch, {"link.tempo_sync": True, "b2b.shared_booth": False})
    with TestClient(app) as client:
        yield app, client


@pytest.fixture
def paired_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[tuple[TestClient, int, str]]:
    """An engine booted over a saved pairing (its LAN door open); ``request.param`` is the booth flag."""
    data_dir_flags = {"link.tempo_sync": True, "b2b.shared_booth": bool(request.param)}
    door_port, token = _seed_saved_pairing(tmp_path / "data")
    app = _engine(tmp_path, monkeypatch, data_dir_flags)
    with TestClient(app) as client:
        assert client.get("/api/v1/b2b/pairing").json()["door"]["port"] == door_port, (
            "control: the saved pairing's door is open"
        )
        yield client, door_port, token


# ---------------------------------------------------------------- tests


@pytest.mark.requirement("B2BBOOTH-16198")
def test_the_engine_resolves_the_booth_flag_on_with_no_flags_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the engine boots with no flags file [then] b2b.shared_booth and link.tempo_sync are on
    (B2BBOOTH-16198, on by default since the two-host walk passed), else stop."""
    app = _engine(tmp_path, monkeypatch, None)
    assert app.state.feature_flags.enabled("b2b.shared_booth") is True, (
        "if the booth is off with no flags file then broken"
    )
    assert app.state.feature_flags.enabled("link.tempo_sync") is True, (
        "if B2B Link is off with no flags file then broken"
    )


def test_the_walk_finds_every_known_booth_route(booth_off: tuple[FastAPI, TestClient]) -> None:
    """[if] the route walk runs [then] it sees every known booth route and the stream, else stop."""
    app, _ = booth_off
    found = _booth_http_routes(app)
    assert found >= KNOWN_ROUTES, f"control: the walk must see the known booth routes; missing {KNOWN_ROUTES - found}"
    assert _booth_ws_routes(app) == {f"{BOOTH_PREFIX}/stream"}


def test_every_mounted_booth_route_is_403_shared_booth_off_while_the_flag_is_off(
    booth_off: tuple[FastAPI, TestClient],
) -> None:
    """[if] the booth flag is off [then] every mounted booth route answers 403 shared_booth_off, else stop."""
    app, client = booth_off
    answers = {(m, p): _request(client, m, p) for m, p in sorted(_booth_http_routes(app))}
    leaks = {
        k: r.status_code
        for k, r in answers.items()
        if r.status_code != 403 or r.json()["detail"]["code"] != "shared_booth_off"
    }
    assert leaks == {}, f"if a booth route answers with the flag off then broken: {leaks}"


@pytest.mark.timeout(20)
def test_the_stream_refuses_the_handshake_while_the_flag_is_off(booth_off: tuple[FastAPI, TestClient]) -> None:
    """[if] the booth flag is off [then] the booth stream refuses the WebSocket handshake, else stop."""
    _, client = booth_off
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"{BOOTH_PREFIX}/stream") as ws:
        first = ws.receive_json()
        pytest.fail(f"if the booth stream accepts with the flag off then broken: it sent {first}")


def test_no_booth_is_built_or_handed_to_the_partner_door_while_off(booth_off: tuple[FastAPI, TestClient]) -> None:
    """[if] booth routes are refused [then] no booth is built and the pairing door holds none, else stop."""
    app, client = booth_off
    for method, path in sorted(_booth_http_routes(app)):
        _request(client, method, path)
    assert getattr(app.state, b2b_booth._BOOTH_KEY, None) is None, (
        "if a refused route still built the booth then broken"
    )
    host = b2b_booth._door_host(app)
    assert host is not None, "control: the engine has a pairing door host"
    assert getattr(host, "booth", None) is None, "if the partner's door can reach a booth while off then broken"


def test_flag_on_control_every_walked_route_is_served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the booth flag is on [then] every walked route reaches its handler (no 404, no off reason), else stop."""
    app = _engine(tmp_path, monkeypatch, {"link.tempo_sync": True, "b2b.shared_booth": True})
    with TestClient(app) as client:
        answers = {(m, p): _request(client, m, p) for m, p in sorted(_booth_http_routes(app))}
    unserved = {
        k: r.status_code
        for k, r in answers.items()
        if (r.status_code == 404 and r.json().get("detail") == "Not Found")
        or (
            r.status_code == 403
            and isinstance(r.json().get("detail"), dict)
            and r.json()["detail"].get("code") == "shared_booth_off"
        )
    }
    assert unserved == {}, f"control: with the flag on every walked route must reach its handler: {unserved}"


@pytest.mark.parametrize("paired_engine", [False], indirect=True)
def test_the_partner_lanes_answer_booth_off_to_the_paired_partner_while_off(
    paired_engine: tuple[TestClient, int, str],
) -> None:
    """[if] the booth flag is off [then] the paired partner's authenticated booth lanes answer 404 booth_off, else stop."""
    _, door_port, token = paired_engine
    assert _door_post(door_port, PARTNER_LANES[0], "not-the-token").status_code == 401, (
        "control: the door checks the token"
    )
    for lane in PARTNER_LANES:
        response = _door_post(door_port, lane, token)
        assert response.status_code == 404 and response.json()["detail"]["code"] == "booth_off", (
            f"if the partner reaches a booth through {lane} while off then broken: {response.status_code} {response.text}"
        )


@pytest.mark.parametrize("paired_engine", [True], indirect=True)
def test_flag_on_control_the_partner_lanes_reach_the_booth(paired_engine: tuple[TestClient, int, str]) -> None:
    """[if] the booth flag is on and the booth exists [then] the partner lanes reach it (no booth_off), else stop."""
    client, door_port, token = paired_engine
    assert client.get(BOOTH_PREFIX).status_code == 200
    for lane in PARTNER_LANES:
        response = _door_post(door_port, lane, token)
        assert not (response.status_code == 404 and "booth_off" in response.text), (
            f"control: {lane} must reach the booth: {response.text}"
        )
