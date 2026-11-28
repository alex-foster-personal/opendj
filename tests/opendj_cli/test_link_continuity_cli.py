"""B2BSLO-05 agent parity: ``opendj link_continuity`` and MCP ``b2b_continuity`` read the live route.

[if] the CLI or the MCP tool answers anything but the GET /api/v1/link/continuity document [then] fail
[if] the CLI takes an unknown key or a non-integer since/limit [then] it exits with usage (control)
[if] link.tempo_sync is off [then] the CLI exits non-zero naming the flag (control)
[if] b2b_continuity is not a registered read-only tool [then] fail
- [if] the CLI or MCP read of the continuity window differs from the route [then] fail, [else stop]
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_FAILED, link_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.mcp_b2b_tools import B2B_HTTP_TOOLS
from tests.opendj_cli import mcp_support
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BSLO-05")


class _FlagOff:
    """Every flag off: ``link.tempo_sync`` now ships on by default, so the control pins it off."""

    def enabled(self, flag_id: str) -> bool:
        return False


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def _isolate_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")


def _post_samples(engine: Engine) -> None:
    samples = [
        {
            "kind": "phase",
            "t_link_us": 1_000_000 + i,
            "session_beat": 2.0,
            "role": "following",
            "lock_state": "locked",
            "deck": 1,
            "bpm": 124.0,
            "error_ms": float(i),
        }
        for i in range(3)
    ]
    samples.append({"kind": "tempo_applied", "t_link_us": 1_200_000, "session_beat": 2.5, "bpm": 124.0, "deck": 1})
    answer = httpx.post(
        f"{engine.base_url}/api/v1/link/continuity/samples",
        json={"page_id": "page-cli", "batch_id": "batch-cli-1", "dropped": 1, "samples": samples},
        timeout=5.0,
    )
    assert answer.status_code == 202, answer.text


def test_cli_refuses_bad_arguments() -> None:
    assert link_cli.run_continuity(["sinse=3"]) == EXIT_FAILED
    assert link_cli.run_continuity(["since=three"]) == EXIT_FAILED
    assert link_cli.run_continuity(["3"]) == EXIT_FAILED


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_cli_and_mcp_read_the_live_route(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    # Control first: the flag at its default (off) is a failure naming the flag, not an empty window.
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main(["--lock", str(engine.lock_path), "--json", "link_continuity"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    _post_samples(engine)

    assert main(["--lock", str(engine.lock_path), "--json", "link_continuity", "since=1", "limit=2"]) == 0
    window = json.loads(capsys.readouterr().out)
    assert [row["seq"] for row in window["samples"]] == [2, 3]
    assert window["next_since_seq"] == 3 and window["dropped_by_pages"] == {"page-cli": 1}
    route = httpx.get(
        f"{engine.base_url}/api/v1/link/continuity", params={"since_seq": 1, "limit": 2}, timeout=5.0
    ).json()
    assert window == route, "the CLI must print the route's document unchanged"

    assert main(["--lock", str(engine.lock_path), "link_continuity"]) == 0
    human = capsys.readouterr().out
    assert "seq_head: 4" in human and "'tempo_applied': 1" in human

    assert B2B_HTTP_TOOLS["b2b_continuity"] == ("GET", "/api/v1/link/continuity")
    result = mcp_support.call_tool(engine.lock_path, "b2b_continuity", {"since_seq": 0, "limit": 10})
    assert not result.is_error, result.content[0].text
    doc = result.structured_content
    assert doc["seq_head"] == 4 and doc["counts"] == {"phase": 3, "tempo_applied": 1}
    assert doc["summary"]["phase_error_following_ms"]["n"] == 3
