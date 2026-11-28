"""``opendj mix-script run|stop|status`` and the matching MCP tools, against a fake HTTP layer.

Requirements: apps/opendj_cli/mix_script_cli.py docstring.

[if] opendj mix-script sends the wrong body, hides a refusal or loses the status document [then] fail, [else stop].
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from apps.opendj_cli import mix_script_cli

pytestmark = pytest.mark.requirement("MIXSCRIPT-16451")

BASE = "http://engine.test"
STATUS = {"running": True, "name": "demo", "pass": 2, "beat": 17.5, "commands_sent": 9, "last_error": None}


def _client(
    calls: list[tuple[str, str, Any]], status_code: int = 200, body: dict[str, Any] | None = None
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        return httpx.Response(status_code, json=body if body is not None else {"status": STATUS})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mix_script_cli, "resolve_origin", lambda _lock: SimpleNamespace(base_url=BASE))


def test_run_posts_the_file_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] mix-script run a.mix runs [then] one POST to /run carries a.mix's text and the summary prints, [else stop]."""
    script = tmp_path / "a.mix"
    script.write_text("loop 4 bars\n", encoding="utf-8")
    calls: list[tuple[str, str, Any]] = []
    assert mix_script_cli.run(["run", str(script)], as_json=False, client=_client(calls)) == 0
    assert calls == [("POST", "/api/v1/mix-script/run", {"text": "loop 4 bars\n"})]
    assert "running demo: pass 2, beat 17.5, commands sent 9" in capsys.readouterr().out


def test_422_prints_the_detail_and_exits_non_zero(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the server answers 422 [then] the detail naming the line is printed and the exit is 1, [else stop]."""
    script = tmp_path / "bad.mix"
    script.write_text("nonsense\n", encoding="utf-8")
    client = _client([], 422, {"detail": "line 1: unknown command 'nonsense'"})
    assert mix_script_cli.run(["run", str(script)], as_json=True, client=client) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["error"] == {"code": "script_invalid", "message": "line 1: unknown command 'nonsense'"}


def test_409_names_the_missing_performance_page(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the server answers 409 client_open false [then] the exit is 1 and the message says to open the page, [else stop]."""
    assert mix_script_cli.run(["stop"], as_json=False, client=_client([], 409, {"client_open": False})) == 1
    assert "no performance page" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("verb", "method", "path", "sent"),
    [("stop", "POST", "/api/v1/mix-script/stop", {}), ("status", "GET", "/api/v1/mix-script", None)],
)
def test_stop_and_status_print_the_status(
    verb: str, method: str, path: str, sent: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] mix-script stop or status runs with --json [then] one request hits its route and the raw status prints, [else stop]."""
    calls: list[tuple[str, str, Any]] = []
    assert mix_script_cli.run([verb], as_json=True, client=_client(calls)) == 0
    assert calls == [(method, path, sent)]
    assert json.loads(capsys.readouterr().out) == STATUS


def test_bad_invocation_sends_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] mix-script gets no verb or a stray argument [then] exit 1 before any request, [else stop]."""
    calls: list[tuple[str, str, Any]] = []
    assert mix_script_cli.run([], as_json=False, client=_client(calls)) == 1
    assert mix_script_cli.run(["status", "x"], as_json=False, client=_client(calls)) == 1
    assert calls == []


def test_mcp_tools_are_registered() -> None:
    """[if] the MCP server is built [then] it lists mix_script_run, mix_script_stop and mix_script_status, [else stop]."""
    from apps.opendj_cli.mcp_server import create_server

    names = {tool.name for tool in asyncio.run(create_server().list_tools())}
    assert {"mix_script_run", "mix_script_stop", "mix_script_status"} <= names
