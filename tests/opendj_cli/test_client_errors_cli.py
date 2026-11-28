"""AGENT-8304: ``opendj client_errors`` and the MCP ``client_errors`` tool are one query.

  - if the CLI --json document and the MCP tool result differ for the same filters then broken
  - if a filter flag is not forwarded to the engine then broken
  - if a bad filter or a dead engine reads as an empty result then broken

[if] the CLI --json document and the MCP tool differ for the same filters, or a bad filter or dead engine reads as empty [then] fail, [else stop].

-Claude
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main
from tests.opendj_cli import mcp_support
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.webui.test_client_errors_filters import _seed


pytestmark = pytest.mark.requirement("AGENT-8304")


@pytest.fixture
def seeded(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    _seed(tmp_path / "client-errors")
    return engine


def _cli_json(engine: Engine, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict]:
    code = main(["--lock", str(engine.lock_path), "--json", "client_errors", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_cli_and_mcp_return_the_same_document(seeded: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, cli_doc = _cli_json(seeded, capsys, "--kind", "console-error", "--build-sha", "aaaa", "--limit", "10")
    assert code == EXIT_CONFIRMED
    mcp_doc = mcp_support.tool_payload(
        mcp_support.call_tool(
            seeded.lock_path, "client_errors", {"kind": "console-error", "build_sha": "aaaa", "limit": 10}
        )
    )
    assert cli_doc == mcp_doc
    assert cli_doc["count"] == 1
    assert cli_doc["errors"] == [
        {
            "timestamp": "2026-11-03T08:00:00.000Z",
            "build_sha": "aaaa111",
            "kind": "console-error",
            "message": "[events-bus] unknown kind 'plays'",
            "event_id": "e2",
        }
    ]


def test_cli_forwards_since_contains_and_limit(seeded: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, doc = _cli_json(seeded, capsys, "--since", "2026-11-03T08:30:00Z", "--contains", "error", "--limit", "1")
    assert code == EXIT_CONFIRMED
    assert [row["event_id"] for row in doc["errors"]] == ["e4"]
    assert doc["filters"]["since"] == "2026-11-03T08:30:00Z"


def test_cli_text_mode_prints_one_line_per_error(seeded: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["--lock", str(seeded.lock_path), "client_errors", "--build-sha", "bbbb"])
    lines = capsys.readouterr().out.splitlines()
    assert code == EXIT_CONFIRMED
    assert lines == [
        "2026-11-03T09:00:00.000Z  bbbb222  console-error  e3  Fetch is aborted",
        "2026-11-03T10:00:00.000Z  bbbb222  window-error  e4  TypeError: x is undefined",
    ]


def test_bad_filters_are_errors_on_both_surfaces(seeded: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    code, doc = _cli_json(seeded, capsys, "--kind", "nope")
    assert code == EXIT_FAILED
    assert doc["error"]["code"] == "request_failed"
    code, doc = _cli_json(seeded, capsys, "--bogus")
    assert code == EXIT_FAILED
    assert doc["error"]["code"] == "usage"
    result = mcp_support.call_tool(seeded.lock_path, "client_errors", {"kind": "nope"})
    assert result.is_error is True
    assert "422" in mcp_support.tool_text(result)


def test_no_engine_is_exit_2_and_a_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    missing = tmp_path / "missing.lock"
    code = main(["--lock", str(missing), "--json", "client_errors"])
    assert code == EXIT_NO_ENGINE
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "engine_not_running"
    result = mcp_support.call_tool(missing, "client_errors", {})
    assert result.is_error is True
    assert "engine_not_running" in mcp_support.tool_text(result)
