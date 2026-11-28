"""``opendj b2b_demo`` against the production app (B2BDEMO-04 parity for "Try a demo").

Runs through ``create_app``, so it also proves the demo router is wired into the real engine.

[if] the link.tempo_sync flag is off [then] b2b_demo status exits non-zero with the 403 reason, [else stop].
[if] status runs with no demo [then] it answers active false, [else stop].
[if] start runs [then] it answers the DEMO machine, or names no_tracks on an empty library; stop answers active false, [else stop].
[if] the verb or a flag is wrong [then] the usage is printed and the exit is non-zero, [else stop].
[if] ``start leave-active`` does not reach the route as ``leave_active`` (B2BDEMO-06) [then] fail, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.test_b2b_peer_cli import _FlagOff, _FlagOn, _isolate_ports
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BDEMO-04")


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_demo_status_start_stop(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    lock = ["--lock", str(engine.lock_path)]
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main([*lock, "--json", "b2b_demo", "status"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)

    assert main([*lock, "--json", "b2b_demo", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["active"] is False

    code = main([*lock, "--json", "b2b_demo", "start", "speed=2"])
    out = capsys.readouterr().out
    if code == 0:
        assert json.loads(out)["machine"] == "Demo DJ (DEMO)"
    else:
        assert "no_tracks" in out, out
    assert main([*lock, "--json", "b2b_demo", "stop"]) == 0
    assert json.loads(capsys.readouterr().out)["active"] is False

    # B2BDEMO-06: "Leave and start demo" from the CLI; with nothing live there is nothing to leave.
    code = main([*lock, "--json", "b2b_demo", "start", "leave-active"])
    out = capsys.readouterr().out
    if code == 0:
        assert json.loads(out)["left_active"] == {
            "link_joined": False,
            "link_peers": 0,
            "paired_with": None,
            "session_with": None,
        }, out
    else:
        assert "no_tracks" in out, out
    assert main([*lock, "--json", "b2b_demo", "stop"]) == 0
    capsys.readouterr()

    assert main([*lock, "b2b_demo", "dance"]) != 0
    assert "usage: opendj b2b_demo" in capsys.readouterr().err
    assert main([*lock, "b2b_demo", "start", "loud=1"]) != 0
    assert "usage: opendj b2b_demo" in capsys.readouterr().err
