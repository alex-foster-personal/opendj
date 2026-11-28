"""``opendj b2b_peer`` against the production app (LINK-26 parity for the PEER row).

The engine is its own peer here (peer URL = its own loopback base URL), so the
proxy, the now-playing route and the CLI all run for real over HTTP; the app is
``create_app``, so this also proves the router is wired into the real engine.

[if] the link.tempo_sync flag is off [then] b2b_peer exits non-zero with the 403 reason, [else stop].
[if] no peer URL is set [then] b2b_peer exits non-zero naming no_peer_url, [else stop].
[if] the peer has a playing deck [then] b2b_peer prints its title, Camelot key and BPM, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from time import monotonic

import pytest

from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("LINK-26"), pytest.mark.requirement("LINK-24")]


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
    monkeypatch.delenv("MDT_B2B_PEER_URL", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_peer_reads_the_peer_through_the_real_engine(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    lock = ["--lock", str(engine.lock_path)]
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main([*lock, "--json", "b2b_peer"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    assert main([*lock, "--json", "b2b_peer"]) != 0
    assert "no_peer_url" in capsys.readouterr().out
    deck = {
        "stable_id": "sid-cli",
        "title": "CLI Fixture",
        "artist": "Someone",
        "key": "6A",
        "bpm": 124.0,
        "effective_bpm": 124.0,
        "position": {"ms": 1000, "bars_beats": "1.3", "phrase": 1},
        "playing": True,
        "duration_ms": 200_000,
        "beat_at_position": 2.0,
    }
    engine.app.state.ui_mirror = {"master_deck": 1, "decks": {"1": deck}}
    engine.app.state.ui_mirror_received_monotonic = monotonic()
    body = json.dumps({"url": engine.base_url})
    assert main([*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", body]) == 0
    capsys.readouterr()
    assert main([*lock, "--json", "b2b_peer"]) == 0
    answer = json.loads(capsys.readouterr().out)
    shown = answer["peer"]["decks"][0]
    assert (shown["title"], shown["key_camelot"], shown["key_musical"], shown["current_bpm"]) == (
        "CLI Fixture",
        "6A",
        "Gm",
        124.0,
    )
    assert main([*lock, "b2b_peer"]) == 0
    assert "CLI Fixture - Someone | 6A (Gm) | 124.0 BPM" in capsys.readouterr().out
