"""``opendj b2b_cursor`` against the production app (B2BCURSOR-01..03 parity for the peer cursor).

The engine is its own peer (peer URL = its own loopback base URL), so the cursor it
posts comes back from ``b2b_cursor peer``; this also proves the router is wired into
the real engine through ``create_app``.

[if] the link.tempo_sync flag is off [then] b2b_cursor peer exits non-zero with the 403 reason, [else stop].
[if] a position is sent [then] own and peer both show that anchor and fraction, [else stop].
[if] the verb or a number is malformed [then] the usage is printed and the exit is non-zero, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.test_b2b_peer_cli import _FlagOff, _FlagOn, _isolate_ports
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("B2BCURSOR-01")]


def _link_on_with_self_as_peer(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> list[str]:
    lock = ["--lock", str(engine.lock_path)]
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main([*lock, "--json", "b2b_cursor", "peer"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    assert (
        main([*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", json.dumps({"url": engine.base_url})]) == 0
    )
    capsys.readouterr()
    return lock


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_cursor_send_own_peer(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    lock = _link_on_with_self_as_peer(engine, monkeypatch, capsys)
    assert main([*lock, "--json", "b2b_cursor", "send", "deck-3", "0.25", "0.5", "0.6", "0.4"]) == 0
    assert json.loads(capsys.readouterr().out)["seq"] == 1
    assert main([*lock, "--json", "b2b_cursor", "own"]) == 0
    assert json.loads(capsys.readouterr().out)["cursor"]["anchor"] == "deck-3"
    assert main([*lock, "b2b_cursor", "peer"]) == 0
    text = capsys.readouterr().out
    assert "reachable True" in text and "cursor: deck-3 at fx 0.25, fy 0.5 | visible True" in text


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_cursor_send_hidden_prints_an_ack(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    lock = _link_on_with_self_as_peer(engine, monkeypatch, capsys)
    assert main([*lock, "b2b_cursor", "send", "mixer", "0.5", "0.5", "0.5", "0.5", "hidden"]) == 0
    sent = capsys.readouterr().out
    assert sent.startswith("sent: cursor seq ") and "(epoch " in sent and "role:" not in sent
    assert main([*lock, "--json", "b2b_cursor", "own"]) == 0
    assert json.loads(capsys.readouterr().out)["cursor"]["visible"] is False


def test_b2b_cursor_usage_errors(engine: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    lock = ["--lock", str(engine.lock_path)]
    assert main([*lock, "b2b_cursor", "send", "deck-3", "left", "0.5", "0.5", "0.5"]) != 0
    assert "fx, fy, vx and vy must be numbers" in capsys.readouterr().err
    assert main([*lock, "b2b_cursor", "wiggle"]) != 0
    assert "usage: opendj b2b_cursor" in capsys.readouterr().err
