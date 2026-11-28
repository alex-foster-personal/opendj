"""PERFREADOUT-12579 agent parity: CLI and MCP read the same top-bar card rows.

- [if] an agent lists MCP tools [then] perf_readouts is there and read-only, [else stop].
- [if] telemetry has not been posted [then] CLI and MCP refuse with no_readouts, [else stop].
- [if] the page posted rows [then] CLI --json and MCP return the same serialized rows, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED
from apps.opendj_cli.mcp_server import create_server
from apps.opendj_cli.perf_readouts_cli import run
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.opendj_cli.mcp_support import call_tool, tool_payload, tool_text
from tests.webui.test_perf_readouts_route import SAMPLES, client_sample, readout_rows

pytestmark = pytest.mark.requirement("PERFREADOUT-12579")


def test_mcp_lists_perf_readouts_as_read_only() -> None:
    """[if] an agent lists MCP tools [then] perf_readouts is present and read-only, [else stop]."""
    tools = {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}
    assert tools["perf_readouts"].read_only_hint is True


def test_cli_and_mcp_refuse_before_any_sample(engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no sample was posted [then] CLI and MCP refuse with no_readouts, [else stop]."""
    assert run([], as_json=True, lock=engine.lock_path) != EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "no_readouts"
    result = call_tool(engine.lock_path, "perf_readouts", {})
    assert result.is_error
    assert "no_readouts" in tool_text(result)


def test_cli_and_mcp_return_the_same_rows(engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the page posted rows [then] CLI and MCP serialize exactly those rows, [else stop]."""
    httpx.post(f"{engine.base_url}{SAMPLES}", json=client_sample(readout_rows()), timeout=5).raise_for_status()
    assert run([], as_json=True, lock=engine.lock_path) == EXIT_CONFIRMED
    cli_rows = json.loads(capsys.readouterr().out)["rows"]
    mcp_rows = tool_payload(call_tool(engine.lock_path, "perf_readouts", {}))["rows"]
    assert cli_rows == mcp_rows == readout_rows()
