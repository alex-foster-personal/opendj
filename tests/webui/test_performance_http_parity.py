"""Issue #12958: one performance action has matching UI dispatch and HTTP order parity (AGENT-03)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from apps.webui.server.routes.commands import router as commands_router
from apps.webui.server.routes.state import router as state_router

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "apps" / "webui" / "frontend"
PROBE = FRONTEND / "tests" / "unit" / "fixtures" / "performance-http-parity-probe.mjs"
MASTER_MUTE_ORDER = {"single": {"type": "master_mute", "muted": True}}


def _isolated_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    return data_dir


def _app(data_dir: Path) -> FastAPI:
    app = FastAPI()
    app.state.data_dir = data_dir
    app.include_router(state_router, prefix="/api/v1")
    app.include_router(commands_router, prefix="/api/v1")
    return app


def _run_node_probe(subcommand: str, stdin_json: dict[str, Any] | None = None) -> dict[str, Any]:
    node = shutil.which("node")
    if node is None:
        pytest.fail("node is not on PATH")
    proc = subprocess.run(
        [node, str(PROBE), subcommand],
        cwd=FRONTEND,
        input=None if stdin_json is None else json.dumps(stdin_json),
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stderr or proc.stdout)
    return json.loads(proc.stdout.strip())


def _run(body: Any, data_dir: Path) -> None:
    async def run() -> None:
        async with AsyncClient(
            transport=ASGITransport(app=_app(data_dir)),
            base_url="http://test",
        ) as client:
            await body(client)

    asyncio.run(run())


async def _put_mirror(client: AsyncClient, **extra: Any) -> int:
    document: dict[str, Any] = {
        "client_open": True,
        "client_id": "tab-parity",
        "decks": {},
        **extra,
    }
    response = await client.put(
        "/api/v1/state/ui-mirror",
        json=document,
        headers={"x-opendj-lease": document["client_id"]},
    )
    return response.status_code


async def _claim_and_complete_with_probe(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
    for _ in range(200):
        await asyncio.sleep(0.01)
        claimed = (await client.get("/api/v1/commands/next")).json()
        if claimed is not None:
            probe_out = _run_node_probe(
                "page-execute",
                {"kind": claimed["kind"], "payload": claimed["payload"]},
            )
            accepted = await client.post(
                f"/api/v1/commands/{claimed['id']}/result",
                json={
                    "steps": probe_out["steps"],
                    "mirror_delta": probe_out["mirror_delta"],
                },
            )
            assert accepted.status_code == 202
            return claimed, probe_out
    raise AssertionError("the open page was never offered the order")


@pytest.mark.requirement("AGENT-03")
def test_master_mute_ui_baseline_matches_agent_order() -> None:
    """[if] master_mute ui-baseline runs [then] agent order mirror_delta is non-empty, [else stop]."""
    baseline = _run_node_probe("ui-baseline")
    assert baseline["master_muted"] is True
    assert baseline["history_type"] == "master_mute"
    assert baseline["mirror_delta_via_agent_order"]["changed"]


@pytest.mark.requirement("AGENT-03")
def test_master_mute_http_order_matches_ui_dispatcher_and_mirror_readback(tmp_path: Path) -> None:
    """[if] master_mute runs on UI and HTTP [then] mirror_delta and ui-mirror agree, [else stop]."""
    data_dir = _isolated_data_dir(tmp_path)
    baseline = _run_node_probe("ui-baseline")

    async def body(client: AsyncClient) -> None:
        assert await _put_mirror(client) == 202
        order = asyncio.create_task(client.post("/api/v1/commands", json=MASTER_MUTE_ORDER))
        claimed, probe_out = await _claim_and_complete_with_probe(client)
        assert claimed["payload"] == MASTER_MUTE_ORDER["single"]

        response = await order
        assert response.status_code == 200
        body_json = response.json()
        assert body_json["steps"][0]["status"] == "succeeded"
        assert body_json["mirror_delta"]["changed"] == probe_out["mirror_delta"]["changed"]
        assert probe_out["master_muted"] == baseline["master_muted"]

        master_slice = probe_out["ui_mirror_master"]
        assert master_slice["muted"] is True
        assert (
            await _put_mirror(client, master={"muted": True, **{k: v for k, v in master_slice.items() if k != "muted"}})
            == 202
        )

        mirror = (await client.get("/api/v1/state/ui-mirror")).json()
        assert mirror["master"]["muted"] is True

        prefs_path = data_dir / "state" / "ui-prefs.json"
        assert prefs_path.is_file()
        on_disk = json.loads(prefs_path.read_text(encoding="utf-8"))
        assert on_disk["master_muted"] is True

    _run(body, data_dir)
