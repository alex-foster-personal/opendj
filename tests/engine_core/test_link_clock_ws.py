"""[if] Link clock changes [then] clock, ping and refusal tests run, [else stop]."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from apps.ableton_link.carabiner import CarabinerClient
from apps.b2b_sync.link_roles import RoleAuthority
from apps.engine_core.link_clock_ws import (
    LINK_CLOCK_POLICY_ERROR_CODE,
    LINK_CLOCK_WS_PATH,
    LINK_FLAG_ID,
    _LINK_CLIENT_KEY,
    build_link_ping_body,
    link_clock_body_for_app,
    link_clock_endpoint,
)
from apps.engine_core.ws import HELLO_TOPIC, WsHub, events_endpoint
from apps.feature_flags import load_flags
from tests.ableton_link.carabiner_sim import SimCarabiner
from tests.feature_flags.support import clear_flag_selection_env, write_flags_file
from tests.support.process_probes import wait_for

pytestmark = [pytest.mark.requirement("LINK-12783")]

EVENTS_PATH = "/api/v1/events"
_FROZEN_LINK_NOW_US = 9_876_543_210
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_ambient_flag_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_flag_selection_env(monkeypatch)


def _app(data_dir: Path, *, hub: WsHub | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if hub is not None:
            hub.bind(asyncio.get_running_loop())
        yield
        if hub is not None:
            hub.unbind()

    app = FastAPI(lifespan=lifespan)
    app.state.feature_flags = load_flags(data_dir)
    if hub is not None:
        app.state.event_hub = hub
        app.add_api_websocket_route(EVENTS_PATH, events_endpoint, name="events")
    app.add_api_websocket_route(LINK_CLOCK_WS_PATH, link_clock_endpoint, name="link_clock")
    return app


def test_flag_off_closes_socket_with_1008(tmp_path: Path) -> None:
    """[if] Link is disabled in the store [then] the socket closes 1008, [else stop]."""
    write_flags_file(tmp_path, {LINK_FLAG_ID: False})
    app = _app(tmp_path)
    flag = app.state.feature_flags.state(LINK_FLAG_ID)
    assert flag.default is True
    assert flag.enabled is False
    assert flag.overridden is True
    with (
        TestClient(app) as client,
        client.websocket_connect(LINK_CLOCK_WS_PATH) as ws,
        pytest.raises(WebSocketDisconnect) as raised,
    ):
        ws.receive_text()
    assert raised.value.code == LINK_CLOCK_POLICY_ERROR_CODE
    assert LINK_FLAG_ID in (raised.value.reason or "")


def test_clock_op_carries_id_and_matches_http_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] clock arrives [then] the answer has its id and HTTP body, [else stop]."""
    monkeypatch.setattr(
        "apps.engine_core.link_clock_ws.link_now_us",
        lambda: _FROZEN_LINK_NOW_US,
    )
    write_flags_file(tmp_path, {LINK_FLAG_ID: True})
    app = _app(tmp_path)
    flag = app.state.feature_flags.state(LINK_FLAG_ID)
    assert flag.default is True
    assert flag.enabled is True
    assert flag.overridden is True
    authority = RoleAuthority("engine-a")
    app.state.link_b2b_role = authority

    with TestClient(app) as client, client.websocket_connect(LINK_CLOCK_WS_PATH) as ws:
        ws.send_text(json.dumps({"id": "c1", "op": "clock"}))
        answer = json.loads(ws.receive_text())

    assert answer["id"] == "c1"
    expected_http = asyncio.run(link_clock_body_for_app(app))
    body = {key: value for key, value in answer.items() if key != "id"}
    assert body == expected_http


def test_ping_op_carries_id_and_matches_http_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] ping arrives [then] the answer has its id and HTTP body, [else stop]."""
    monkeypatch.setattr(
        "apps.engine_core.link_clock_ws.link_now_us",
        lambda: _FROZEN_LINK_NOW_US,
    )
    write_flags_file(tmp_path, {LINK_FLAG_ID: True})
    app = _app(tmp_path)

    with TestClient(app) as client, client.websocket_connect(LINK_CLOCK_WS_PATH) as ws:
        ws.send_text(json.dumps({"id": "p1", "op": "ping"}))
        answer = json.loads(ws.receive_text())

    assert answer["id"] == "p1"
    assert answer == {"id": "p1", **build_link_ping_body()}


def test_joined_but_silent_carabiner_returns_503_on_socket(tmp_path: Path) -> None:
    """[if] HTTP would return 503 [then] the socket answers id, status and detail, [else stop]."""
    write_flags_file(tmp_path, {LINK_FLAG_ID: True})
    app = _app(tmp_path)
    client = CarabinerClient(port=19997)
    setattr(app.state, _LINK_CLIENT_KEY, client)
    detail = f"Carabiner on {client.address} has not reported the session yet"

    with TestClient(app) as client_http, client_http.websocket_connect(LINK_CLOCK_WS_PATH) as ws:
        ws.send_text(json.dumps({"id": 7, "op": "clock"}))
        answer = json.loads(ws.receive_text())

    assert answer == {"id": 7, "status": 503, "detail": detail}


def test_connected_session_clock_matches_snapshot_helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] Carabiner is live [then] WS matches link_clock_body_for_app, [else stop]."""
    monkeypatch.setattr(
        "apps.engine_core.link_clock_ws.link_now_us",
        lambda: _FROZEN_LINK_NOW_US,
    )
    sim = SimCarabiner(bpm=128.0, peers=1, now_us=lambda: _FROZEN_LINK_NOW_US)
    link_client = CarabinerClient(port=sim.port)
    link_client.start()
    wait_for(lambda: link_client.snapshot().connected, timeout_s=3.0, what="carabiner status")

    write_flags_file(tmp_path, {LINK_FLAG_ID: True})
    app = _app(tmp_path)
    setattr(app.state, _LINK_CLIENT_KEY, link_client)
    with TestClient(app) as client, client.websocket_connect(LINK_CLOCK_WS_PATH) as ws:
        ws.send_text(json.dumps({"id": "live", "op": "clock"}))
        answer = json.loads(ws.receive_text())
        expected = asyncio.run(link_clock_body_for_app(app))

    link_client.stop()
    sim.close()

    body = {key: value for key, value in answer.items() if key != "id"}
    assert body == expected


def test_link_clock_socket_is_not_the_events_hub(tmp_path: Path) -> None:
    """[if] clock and events sockets open [then] neither shares a connection, [else stop]."""
    hub = WsHub(contract_rev="rev", engine_version="0.0.0")
    write_flags_file(tmp_path, {LINK_FLAG_ID: True})
    app = _app(tmp_path, hub=hub)
    with (
        TestClient(app) as client,
        client.websocket_connect(EVENTS_PATH) as events_ws,
        client.websocket_connect(LINK_CLOCK_WS_PATH) as clock_ws,
    ):
        hello = json.loads(events_ws.receive_text())
        assert hello["topic"] == HELLO_TOPIC
        clock_ws.send_text(json.dumps({"id": "x", "op": "ping"}))
        ping = json.loads(clock_ws.receive_text())
        assert ping["id"] == "x"
        assert "link_now_us" in ping


def test_explicit_false_override_closes_socket_with_1008(tmp_path: Path) -> None:
    """[if] an override disables Link [then] the socket closes 1008, [else stop]."""
    write_flags_file(tmp_path, {LINK_FLAG_ID: False})
    app = _app(tmp_path)
    flag = app.state.feature_flags.state(LINK_FLAG_ID)
    assert flag.default is True
    assert flag.enabled is False
    assert flag.overridden is True
    with (
        TestClient(app) as client,
        client.websocket_connect(LINK_CLOCK_WS_PATH) as ws,
        pytest.raises(WebSocketDisconnect) as raised,
    ):
        ws.receive_text()
    assert raised.value.code == LINK_CLOCK_POLICY_ERROR_CODE
    assert LINK_FLAG_ID in (raised.value.reason or "")


def test_missing_flag_store_closes_socket_with_1008() -> None:
    """[if] no flag store exists [then] the socket closes 1008, [else stop]."""
    app = FastAPI()
    app.add_api_websocket_route(LINK_CLOCK_WS_PATH, link_clock_endpoint, name="link_clock")
    with (
        TestClient(app) as client,
        client.websocket_connect(LINK_CLOCK_WS_PATH) as ws,
        pytest.raises(WebSocketDisconnect) as raised,
    ):
        ws.receive_text()
    assert raised.value.code == LINK_CLOCK_POLICY_ERROR_CODE
    assert LINK_FLAG_ID in (raised.value.reason or "")


def test_undeclared_flag_store_closes_socket_with_1008(tmp_path: Path) -> None:
    """[if] the flag registry omits Link [then] the socket closes 1008, [else stop]."""
    app = FastAPI()
    app.state.feature_flags = load_flags(tmp_path, defs=())
    app.add_api_websocket_route(LINK_CLOCK_WS_PATH, link_clock_endpoint, name="link_clock")
    with (
        TestClient(app) as client,
        client.websocket_connect(LINK_CLOCK_WS_PATH) as ws,
        pytest.raises(WebSocketDisconnect) as raised,
    ):
        ws.receive_text()
    assert raised.value.code == LINK_CLOCK_POLICY_ERROR_CODE
    assert LINK_FLAG_ID in (raised.value.reason or "")


_REAL_ENGINE_BOOT = """
import json
import os
from pathlib import Path
from starlette.testclient import TestClient

from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig
from apps.engine_core.link_clock_ws import LINK_CLOCK_WS_PATH

data_dir = Path(os.environ["MDT_DATA_DIR"])
app = create_app(EngineConfig(data_dir=data_dir))
with TestClient(app, base_url="http://127.0.0.1") as client:
    health = client.get("/api/v1/health")
    assert health.status_code == 200, health.text
    flags = client.get("/api/v1/flags")
    assert flags.status_code == 200, flags.text
    link = next(flag for flag in flags.json()["flags"] if flag["flag_id"] == "link.tempo_sync")
    assert link["default"] is True
    assert link["enabled"] is True
    assert link["overridden"] is True
    with client.websocket_connect(LINK_CLOCK_WS_PATH) as ws:
        ws.send_text(json.dumps({"id": "p1", "op": "ping"}))
        ping = json.loads(ws.receive_text())
        assert ping["id"] == "p1"
        assert isinstance(ping["link_now_us"], int)
        assert ping["link_now_us"] > 0
        ws.send_text(json.dumps({"id": "c1", "op": "clock"}))
        clock = json.loads(ws.receive_text())
        assert clock["id"] == "c1"
        assert clock["enabled"] is False
        assert clock["connected"] is False
print(json.dumps({"health": health.json(), "flags": link, "ping": ping, "clock": clock}))
"""


def test_real_engine_boot_loads_link_flag_and_serves_socket(tmp_path: Path) -> None:
    """[if] the engine boots with Link enabled [then] ping and clock work, [else stop]."""
    data_dir = tmp_path / "engine-data"
    data_dir.mkdir()
    write_flags_file(data_dir, {LINK_FLAG_ID: True})
    env = {
        **os.environ,
        "MDT_DATA_DIR": str(data_dir),
        "MDT_PLUGIN_DEV": "1",
        "MDT_LIBRARY_MODE": "local",
        "MUSIC_DJ_STATE_BACKEND": "sqlite",
        "ODJ_AUDIO_ENGINE": "off",
        "MUSIC_DJ_AUTO_ANALYZE": "off",
        "MUSIC_DJ_LIBRARY_JOBS": "off",
        "MUSIC_DJ_COVERAGE_DRAIN": "off",
        "MUSIC_DJ_AHEAD_ANALYSIS": "off",
        "MUSIC_DJ_GRID_PHASE_PRECOMPUTE": "off",
        "MUSIC_DJ_SAMPLER_PRERENDER": "off",
        "MDT_CLOUDSYNC_SCHEDULER": "0",
    }
    env.pop("MDT_BUILD_PROFILE", None)
    env.pop("MDT_FEATURE_FLAGS_FILE", None)
    env.pop("OPENDJ_TEST_PROVIDER_KEY", None)
    result = subprocess.run(
        [sys.executable, "-c", _REAL_ENGINE_BOOT],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (
        f"engine exited {result.returncode}\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )
