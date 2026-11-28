"""CRASH-16130: ``opendj crashes`` reads the engine's crash list.

[if] crashes are on disk [then] the CLI lists them (JSON equal to the route's document) and --mark-seen hides them from --unseen, [else stop].

-Claude
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED
from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("CRASH-16130")


@pytest.fixture
def crashed(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    data_dir = tmp_path / "crash-data"
    (data_dir / "logs").mkdir(parents=True)
    rows = [
        {
            "id": "aaaa",
            "at": "2026-11-18T09:00:00.000Z",
            "kind": "engine-exit",
            "reason": "exit code 1",
            "build": {"git_sha": "abc"},
            "mode": "performance",
        },
        {
            "id": "bbbb",
            "at": "2026-11-18T10:00:00.000Z",
            "kind": "renderer-gone",
            "reason": "crashed",
            "build": None,
            "mode": None,
        },
    ]
    (data_dir / "logs" / "crashes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(engine.app.state, "data_dir", data_dir, raising=False)
    return engine


def _cli_json(engine: Engine, capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict]:
    code = main(["--lock", str(engine.lock_path), "--json", "crashes", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_cli_lists_what_the_route_lists(crashed: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the CLI lists crashes [then] its JSON equals GET /api/v1/crashes, [else stop]."""
    code, doc = _cli_json(crashed, capsys)
    assert code == EXIT_CONFIRMED, doc
    assert doc == httpx.get(f"{crashed.base_url}/api/v1/crashes", params={"unseen": "false", "limit": 50}).json()
    assert [c["id"] for c in doc["crashes"]] == ["bbbb", "aaaa"]


def test_mark_seen_hides_them_from_unseen(crashed: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] --unseen --mark-seen runs once [then] a second --unseen lists nothing, [else stop]."""
    code, doc = _cli_json(crashed, capsys, "--unseen", "--mark-seen")
    assert code == EXIT_CONFIRMED and doc["marked_seen"] == 2
    _code, again = _cli_json(crashed, capsys, "--unseen")
    assert again["crashes"] == [] and again["unseen_count"] == 0


def test_bad_limit_is_a_usage_error(crashed: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] --limit 0 is passed [then] the CLI refuses with a usage error, not an empty list, [else stop]."""
    code = main(["--lock", str(crashed.lock_path), "--json", "crashes", "--limit", "0"])
    assert code == EXIT_FAILED
    assert "limit" in capsys.readouterr().out
