"""Issue #10127: the channel EQ voicing (`eq_voicing`) over HTTP, and in the mixer mirror agents read.

[if] GET has no eq_voicing or it defaults to anything but current [then] fail, [else stop].
[if] a PUT of djm does not land in ui-prefs.json and read back [then] fail, [else stop].
[if] a set other than current|djm, or an explicit null, is accepted [then] fail, [else stop].
[if] EQ voicing changes [then] HTTP transport and the mixer mirror agree, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes.commands import router as commands_router
from apps.webui.server.routes.performance_headphones import router as headphones_router
from apps.webui.server.routes.state import router as state_router
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.webui.test_performance_headphones import _DEFAULT_HEADPHONES

pytestmark = [pytest.mark.requirement("MIXUX-16945")]

KEY = "eq_voicing"


@pytest.fixture
def prefs_client(tmp_path: Path) -> Iterator[TestClient]:
    data_dir = tmp_path / "data"
    state_path = data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        state_db_path=str(state_path),
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        yield client


def test_eq_voicing_defaults_to_current(prefs_client: TestClient) -> None:
    """[if] a fresh install reads anything but current [then] fail, [else stop]."""
    assert prefs_client.get("/api/v1/ui-prefs").json()[KEY] == "current"


def test_eq_voicing_put_persists_and_reads_back(prefs_client: TestClient, tmp_path: Path) -> None:
    """[if] PUT djm does not persist or disturbs master_mono [then] fail, [else stop]."""
    response = prefs_client.put("/api/v1/ui-prefs", json={KEY: "djm"})
    assert response.status_code == 200, response.text
    assert response.json()[KEY] == "djm"
    on_disk = json.loads((tmp_path / "data" / "state" / "ui-prefs.json").read_text(encoding="utf-8"))
    assert on_disk[KEY] == "djm"
    assert prefs_client.get("/api/v1/ui-prefs").json()[KEY] == "djm"
    assert prefs_client.get("/api/v1/ui-prefs").json()["master_mono"] is False
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: "current"}).json()[KEY] == "current"


@pytest.mark.parametrize("bad", ["loud", "DJM", 1, True, None])
def test_eq_voicing_refuses_an_unknown_set(prefs_client: TestClient, bad: object) -> None:
    """[if] a set outside current|djm or an explicit null is accepted [then] fail, [else stop]."""
    assert prefs_client.put("/api/v1/ui-prefs", json={KEY: bad}).status_code == 422


@pytest.mark.parametrize("voicing", ["current", "djm"])
def test_eq_voicing_command_and_headphone_mixer_readback(voicing: str) -> None:
    """[if] EQ is sent over HTTP [then] the page receives it and GET mirrors it, [else stop]."""
    app = FastAPI()
    app.include_router(state_router, prefix="/api/v1")
    app.include_router(commands_router, prefix="/api/v1")
    app.include_router(headphones_router, prefix="/api/v1")

    async def run() -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            mirror = {"client_open": True, "mixer": {"headphones": _DEFAULT_HEADPHONES, KEY: "current"}}
            assert (await client.put("/api/v1/state/ui-mirror", json=mirror)).status_code == 202
            command = {"type": "eq_voicing", "set": voicing}
            order = asyncio.create_task(client.post("/api/v1/commands", json={"single": command}))
            try:
                claimed = None
                for _ in range(200):
                    await asyncio.sleep(0.01)
                    response = await client.get("/api/v1/commands/next")
                    assert response.status_code == 200
                    claimed = response.json()
                    if claimed is not None:
                        break
                assert claimed is not None, "the page was never offered the EQ command"
                assert claimed["kind"] == "single"
                assert claimed["payload"] == command
                # The page is a dependency of the HTTP transport under test. Its actual
                # dispatcher and mirror producer are exercised in eq-voicing.test.mjs.
                mirror["mixer"][KEY] = voicing
                assert (await client.put("/api/v1/state/ui-mirror", json=mirror)).status_code == 202
                result = {"steps": [{"status": "succeeded"}], "mirror_delta": {"changed": {"mixer": {KEY: voicing}}}}
                assert (await client.post(f"/api/v1/commands/{claimed['id']}/result", json=result)).status_code == 202
                assert (await asyncio.wait_for(order, timeout=2)).status_code == 200
                got = await client.get("/api/v1/performance/headphones")
                assert got.status_code == 200, got.text
                assert got.json()["mixer"][KEY] == voicing
            finally:
                order.cancel()

    asyncio.run(run())


def test_headphone_mixer_comes_from_the_same_reporting_page() -> None:
    """[if] two pages disagree [then] the selected page owns both mixer and phones, [else stop]."""
    app = FastAPI()
    app.include_router(state_router, prefix="/api/v1")
    app.include_router(headphones_router, prefix="/api/v1")
    with TestClient(app) as client:
        for client_id, status, voicing in [("operator", "listed", "djm"), ("agent", "not_checked", "current")]:
            headphones = {
                **_DEFAULT_HEADPHONES,
                "device_access": {**_DEFAULT_HEADPHONES["device_access"], "status": status},
            }
            mirror = {"client_open": True, "client_id": client_id, "mixer": {"headphones": headphones, KEY: voicing}}
            assert client.put("/api/v1/state/ui-mirror", json=mirror).status_code == 202
        got = client.get("/api/v1/performance/headphones")
        assert got.status_code == 200, got.text
        assert got.json()["reporting_client_id"] == "operator"
        assert got.json()["mixer"][KEY] == "djm"
