"""REMOTE-CTL: opendj remote and MCP remote_* parity (issue #10434).

[if] MCP lists tools [then] five remote_* verbs match REMOTE_VERBS, [else stop].
[if] CLI start runs [then] status shows listening code and address, [else stop].
[if] forget runs [then] device gone and ping 401, [else stop].
[if] MCP remote_* runs [then] same documents as CLI, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli import remote_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.helptext import LIST_VERBS_FOOTER
from apps.opendj_cli.mcp_server import create_server
from apps.webui.server.remote_control import PAIR_PATH, PING_PATH
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.opendj_cli.mcp_support import call_tool, tool_payload

pytestmark = pytest.mark.requirement("REMOTE-CTL-12096")


@pytest.fixture
def isolated_engine(engine: Any, tmp_path: Path) -> Iterator[Any]:
    state_db = tmp_path / "state" / "state.db"
    state_db.parent.mkdir(parents=True, exist_ok=True)
    engine.app.state.state_db_path = str(state_db)
    yield engine
    remote_cli.run(["stop"], as_json=True, lock=engine.lock_path)


def test_mcp_cli_remote_verb_parity() -> None:
    """[if] tool list runs [then] remote_* matches REMOTE_VERBS and helptext, [else stop]."""

    tools = {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}
    # remote_speaker_* are the remote speaker's tools, outside REMOTE_VERBS (issue #15271).
    remote_names = {name for name in tools if name.startswith("remote_") and not name.startswith("remote_speaker_")}
    assert remote_names == {f"remote_{verb}" for verb in remote_cli.REMOTE_VERB_NAMES}
    assert remote_cli.REMOTE_VERB_NAMES == ("start", "stop", "status", "rotate", "forget")
    assert tools["remote_status"].read_only_hint is True
    assert tools["remote_forget"].destructive_hint is True
    assert tools["remote_start"].destructive_hint is False
    assert tools["remote_start"].read_only_hint is False
    for verb in remote_cli.REMOTE_VERB_NAMES:
        assert verb in remote_cli.USAGE
        assert verb in LIST_VERBS_FOOTER


def test_cli_start_and_status(isolated_engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] opendj remote start [then] GET listening and status prints code, [else stop]."""

    code = remote_cli.run(["start", "--port", "0"], as_json=True, lock=isolated_engine.lock_path)
    assert code == EXIT_CONFIRMED
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "listening"
    assert doc.get("code")
    assert doc.get("address") or doc.get("address_error")
    got = httpx.get(
        isolated_engine.base_url + "/api/v1/performance/remote-control",
        timeout=15,
    )
    assert got.json()["status"] == "listening"
    capsys.readouterr()
    text_code = remote_cli.run(["status"], as_json=False, lock=isolated_engine.lock_path)
    assert text_code == EXIT_CONFIRMED
    text = capsys.readouterr().out
    assert doc["code"] in text
    assert f":{doc['port']}" in text


def test_cli_forget_removes_device(isolated_engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] forget after pair [then] status empty and ping 401, [else stop]."""

    assert remote_cli.run(["start", "--port", "0"], as_json=True, lock=isolated_engine.lock_path) == EXIT_CONFIRMED
    started = json.loads(capsys.readouterr().out)
    port = int(started["port"])
    code = started["code"]
    with httpx.Client(trust_env=False, timeout=10) as lan:
        paired = lan.post(
            f"http://127.0.0.1:{port}{PAIR_PATH}",
            json={"code": code, "device_name": "CLI phone"},
            headers={"host": f"127.0.0.1:{port}"},
        )
        assert paired.status_code == 201, paired.text
        body = paired.json()
        device_id = body["device_id"]
        token = body["token"]
    capsys.readouterr()
    forget_code = remote_cli.run(["forget", device_id], as_json=True, lock=isolated_engine.lock_path)
    assert forget_code == EXIT_CONFIRMED
    capsys.readouterr()
    status_code = remote_cli.run(["status"], as_json=True, lock=isolated_engine.lock_path)
    assert status_code == EXIT_CONFIRMED
    status_doc = json.loads(capsys.readouterr().out)
    assert device_id not in {d["device_id"] for d in status_doc.get("devices") or []}
    with httpx.Client(trust_env=False, timeout=10) as lan:
        ping = lan.get(
            f"http://127.0.0.1:{port}{PING_PATH}",
            headers={"host": f"127.0.0.1:{port}", "authorization": f"Bearer {token}"},
        )
        assert ping.status_code == 401
    capsys.readouterr()
    bad = remote_cli.run(["forget", "unknown-device"], as_json=True, lock=isolated_engine.lock_path)
    assert bad == EXIT_FAILED
    err = json.loads(capsys.readouterr().out)
    assert err["error"]["code"] == "request_failed"


def test_cli_usage_refusals(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] bad argv [then] usage error in json, [else stop]."""

    for argv in ([], ["start", "--port", "x"], ["forget"], ["bogus"]):
        capsys.readouterr()
        code = remote_cli.run(argv, as_json=True, lock=None)
        assert code != EXIT_CONFIRMED
        payload = json.loads(capsys.readouterr().out)
        assert payload["error"]["code"] == "usage"


def test_mcp_remote_verbs_drive_engine(isolated_engine: Any) -> None:
    """[if] MCP remote_* runs [then] listening rotate and off, [else stop]."""

    start_doc = tool_payload(call_tool(isolated_engine.lock_path, "remote_start", {"port": 0}))
    assert start_doc["status"] == "listening"
    port = start_doc["port"]
    status_doc = tool_payload(call_tool(isolated_engine.lock_path, "remote_status", {}))
    assert status_doc["port"] == port
    rotate_doc = tool_payload(call_tool(isolated_engine.lock_path, "remote_rotate", {}))
    assert rotate_doc["code"] != start_doc["code"]
    stop_doc = tool_payload(call_tool(isolated_engine.lock_path, "remote_stop", {}))
    assert stop_doc["status"] == "off"


def test_main_remote_status_subcommand(isolated_engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] main remote status [then] exit 0 with status key, [else stop]."""

    remote_cli.run(["start", "--port", "0"], as_json=True, lock=isolated_engine.lock_path)
    capsys.readouterr()
    code = main(["--json", "--lock", str(isolated_engine.lock_path), "remote", "status"])
    assert code == EXIT_CONFIRMED
    payload = json.loads(capsys.readouterr().out)
    assert "status" in payload
