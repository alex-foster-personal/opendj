"""``opendj b2b_booth transfer`` against the production app (B2BBOOTH-48 agent parity).

[if] b2b_booth transfer does not read GET /api/v1/b2b/booth/transfer [then] broken, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli import b2b_booth_cli
from apps.opendj_cli.__main__ import main
from apps.webui import port_config
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BBOOTH-48")


class _FlagsOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id in ("link.tempo_sync", "b2b.shared_booth")


def test_transfer_maps_to_its_route_and_takes_no_arguments() -> None:
    assert b2b_booth_cli.request_for(["transfer"]) == ("GET", "/api/v1/b2b/booth/transfer", None)
    with pytest.raises(b2b_booth_cli.BoothUsage):
        b2b_booth_cli.request_for(["transfer", "deck:1"])


def test_b2b_booth_transfer_reads_the_real_route(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MUSIC_DJ_BACKEND_PORT", str(engine.port))
    monkeypatch.setenv("MUSIC_DJ_FRONTEND_PORT", str(engine.port + 1 if engine.port < 65535 else engine.port - 1))
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagsOn(), raising=False)
    lock = ["--lock", str(engine.lock_path)]
    assert main([*lock, "b2b_booth", "transfer"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["epoch"] is None and status["tracks"] == [] and status["cache"]["files"] == []
    assert status["pacing"]["target_qdelay_ms"] > 0
