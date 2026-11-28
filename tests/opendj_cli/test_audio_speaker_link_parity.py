"""AUDIO-DEVICE-05 agent parity: the Reconnect speaker shell step over MCP and the CLI.

- [if] an agent lists MCP tools [then] reconnect is destructive and the reads are read-only, [else stop].
- [if] OPENDJ_MCP_ENABLE_DESTRUCTIVE is not set [then] reconnect is refused before any engine call, [else stop].
- [if] an agent reads output health over MCP [then] it gets the engine's verdict document, [else stop].
- [if] the CLI reconnect runs without exactly --confirm [then] it refuses with usage, [else stop].
- [if] the engine cannot reconnect (no shell) [then] the CLI exits non-zero with the reason, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from apps.opendj_cli import EXIT_CONFIRMED
from apps.opendj_cli.audio_output_health_cli import run_reconnect_speaker
from apps.opendj_cli.mcp_server import create_server
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.opendj_cli.mcp_support import call_tool, closed_gate_env, tool_payload, tool_text

pytestmark = pytest.mark.requirement("AUDIO-DEVICE-05")


def test_mcp_lists_reconnect_as_destructive_and_the_reads_as_read_only() -> None:
    tools = {tool.name: tool.annotations for tool in asyncio.run(create_server().list_tools())}
    for name in ("audio_output_health", "audio_input_devices", "audio_reconnect_speaker"):
        assert name in tools, f"if {name} is missing then the I/O panel has no agent parity"
    assert tools["audio_reconnect_speaker"].destructive_hint is True
    assert tools["audio_output_health"].read_only_hint is True
    assert tools["audio_input_devices"].read_only_hint is True


def test_mcp_reconnect_is_refused_with_the_gate_closed() -> None:
    result = call_tool(None, "audio_reconnect_speaker", {}, env=closed_gate_env())
    assert result.is_error, "if reconnect runs with the destructive gate shut then the gate is broken"
    assert "destructive_blocked" in tool_text(result)


def test_mcp_output_health_returns_the_engine_document(engine: Any) -> None:
    payload = tool_payload(call_tool(engine.lock_path, "audio_output_health", {}))
    assert payload["verdict"] in {"ok", "not_delivering", "unknown", "muted_by_jack"}
    assert "acoustic_proof" in payload, "if the proof field is missing then agents cannot see the mic verdict"


def test_cli_reconnect_refuses_without_confirm(capsys: pytest.CaptureFixture[str]) -> None:
    code = run_reconnect_speaker([], as_json=True, lock=None)
    assert code != EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"


def test_cli_reconnect_reports_the_engine_refusal(engine: Any, capsys: pytest.CaptureFixture[str]) -> None:
    code = run_reconnect_speaker(["--confirm"], as_json=True, lock=engine.lock_path)
    out = json.loads(capsys.readouterr().out)
    assert code != EXIT_CONFIRMED, "if a reconnect with no shell exits 0 then the CLI claims a fix that did not happen"
    assert out["detail"]["reconnected"] is False
    assert out["detail"]["error"]
