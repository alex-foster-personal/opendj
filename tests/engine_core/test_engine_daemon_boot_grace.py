"""The packaged engine arms the PERF-BOOT-01 boot grace; a bare ``create_app`` does not (PERF-MON16 round 6).

The webui daemon armed the grace in ``app_boot``; the engine the desktop shell runs (``apps.engine_core serve``)
never did, so the coverage drain, coverage re-measure and path availability refresher started at once beside the
launch's library index (16 to 25 s on silver's 15k-track library against 4.6 s alone).

Regression one-liners:
  - [if] the engine's daemon app has no active boot grace [then] broken, [else stop].
  - [if] ``apps.engine_core serve`` builds its app without ``create_daemon_app`` [then] broken, [else stop].
  - [if] a bare ``create_app`` arms a grace (tests would wait on it) [then] broken, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.engine_core import app as engine_app
from apps.engine_core import boot as engine_boot
from apps.engine_core.config import EngineConfig
from apps.webui.server import boot_grace

pytestmark = pytest.mark.requirement("PERF-15413")


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    target = tmp_path / "data"
    (target / "state").mkdir(parents=True)
    monkeypatch.setenv("MDT_DATA_DIR", str(target))
    monkeypatch.setenv("MDT_LIBRARY_MODE", "local")
    return target


def test_the_daemon_app_arms_the_boot_grace_and_a_bare_app_does_not(data_dir: Path) -> None:
    """[if] the daemon app has no active grace, or a bare create_app has one [then] broken, [else stop]."""
    daemon = engine_app.create_daemon_app(EngineConfig(data_dir=data_dir))
    grace = boot_grace.for_app(daemon)
    assert grace is not boot_grace.NO_GRACE
    assert grace.active(), "the engine booted with its scanners free to race the first library index"
    bare = engine_app.create_app(EngineConfig(data_dir=data_dir))
    assert boot_grace.for_app(bare) is boot_grace.NO_GRACE


def test_the_serve_entry_point_builds_the_daemon_app() -> None:
    """[if] ``apps.engine_core serve`` builds its app without create_daemon_app [then] broken, [else stop]."""
    source = Path(engine_boot.__file__).read_text()
    assert "create_daemon_app(cfg, lock=lock)" in source
    assert "= create_app(cfg" not in source
