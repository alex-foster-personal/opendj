"""Clock CLI through the real daemon and its persisted preference routes.

[if] clock query or update succeeds [then] CLI prints the REST read model, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from apps.feature_flags import load_flags
from apps.lighting.contract import LIGHTING_FLAG_ID
from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_ENGINE
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.lighting_cli import _parser
from apps.opendj_cli.lighting_clock_cli import _clock_state
from tests.opendj_cli.conftest import Engine, blank_mirror
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401

pytestmark = pytest.mark.requirement("LIGHT-12848")


def test_clock_cli_queries_updates_and_preserves_refusal_codes(
    engine: Engine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    flag_dir = tmp_path / "flags"
    flag_dir.mkdir()
    (flag_dir / "feature-flags.json").write_text(json.dumps({LIGHTING_FLAG_ID: True}), encoding="utf-8")
    engine.app.state.feature_flags = load_flags(flag_dir)
    engine.app.state.data_dir = tmp_path
    mirror = blank_mirror()
    mirror["master_deck"] = 2
    mirror["decks"]["1"]["stable_id"] = "clock-track-1"
    mirror["decks"]["2"]["stable_id"] = "clock-track-2"
    httpx.put(f"{engine.base_url}/api/v1/state/ui-mirror", json=mirror, timeout=10.0).raise_for_status()
    prefix = ["--lock", str(engine.lock_path), "--json", "lighting", "clock"]
    assert main(prefix) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == {
        "clock_source": "master",
        "effective_deck": "2",
        "unavailable_reason": None,
    }
    assert main([*prefix, "deck-1"]) == EXIT_CONFIRMED
    selected = json.loads(capsys.readouterr().out)
    assert selected == {
        "clock_source": "deck-1",
        "effective_deck": "1",
        "unavailable_reason": None,
    }
    for selector, code in (
        ("deck-3", "lighting_clock_deck_empty"),
        ("deck-9", "lighting_clock_bad_deck"),
    ):
        assert main([*prefix, selector]) == EXIT_FAILED
        assert json.loads(capsys.readouterr().out)["error"]["code"] == code
    assert main(prefix) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == selected
    assert main(["--lock", str(engine.lock_path), "lighting", "clock", "--json"]) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == selected
    assert main(["--lock", str(engine.lock_path), "lighting", "clock"]) == EXIT_CONFIRMED
    assert "deck-1" in capsys.readouterr().out


def test_clock_cli_missing_explicit_lock_fails_as_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.lock"
    assert main(["--json", "--lock", str(missing), "lighting", "clock"]) == EXIT_NO_ENGINE
    body = json.loads(capsys.readouterr().out)
    assert body["error"]["code"] == "engine_not_running"
    assert str(missing) in body["error"]["message"]


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"clock_source": "master", "unavailable_reason": "lighting_clock_mirror_unavailable"},
        {"clock_source": "master", "effective_deck": 2, "unavailable_reason": None},
        {"clock_source": "deck-9", "effective_deck": "9", "unavailable_reason": None},
        {"clock_source": "master", "effective_deck": None, "unavailable_reason": None},
        {"clock_source": "master", "effective_deck": "2", "unavailable_reason": ""},
        {"clock_source": "deck-1", "effective_deck": "2", "unavailable_reason": None},
    ],
)
def test_clock_cli_rejects_malformed_read_models(payload: object) -> None:
    with pytest.raises(TypeError):
        _clock_state(payload)


def test_existing_monitor_and_replay_still_parse_without_clock_source() -> None:
    monitor = _parser().parse_args(["monitor", "--artnet"])
    replay = _parser().parse_args(["replay", "frames.json", "--at", "1", "--json"])
    assert monitor.verb == "monitor"
    assert monitor.artnet is True
    assert replay.verb == "replay"
    assert replay.at == 1.0
    assert replay.json is True
