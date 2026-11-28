"""The launch's library scans and the library-jobs drain wait for the launch's index (PERF round 13).

Measured in the installed app, Wed 18 Nov 2026 (the index line from PERF-16180): the launch index took
30.8 s, its own CPU 12.9 s, while the page's two library scans (beatgrid flags, audio quality, POSTed
8 s after launch) used 8.7 s and 8.5 s of CPU and the library-jobs drain 10.9 s, all inside the build.
The other background scanners already hold their first pass for the boot grace (PERF-BOOT-01).

Regression lines:
  - if a background grid or audio quality scan starts inside the boot grace then the launch index competes with it
  - if a scan stopped inside the grace still runs then shutdown waits on a scan nobody wants
  - if the blocking (CLI) scan waits for the grace then a headless engine's command hangs
  - if the library-jobs drain ticks inside the grace then the same competition
  - if the app's runners are not built with the app's grace then the packaged engine never holds them

[if] a scan or a jobs tick runs inside the grace, or a blocking scan waits for it [then] fail, [else stop].
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.webui.server import audio_quality_scan, grid_quality_scan, library_jobs_autostart
from apps.webui.server import boot_grace as bg
from apps.webui.server.scan_runner import ScanRunner

pytestmark = pytest.mark.requirement("PERF-16182")

SETTLE_S = 0.3


@dataclass
class Done:
    ok: bool = True


def _runner(grace: bg.BootGrace) -> ScanRunner[Done]:
    return ScanRunner(thread_name="perf-test-scan", label="perf-test", grace=grace)


def test_a_background_scan_waits_for_the_grace_then_runs() -> None:
    """[if] a background scan is started inside the grace [then] it runs only once the grace ends, [else stop]."""
    grace = bg.BootGrace(60.0)
    ran = threading.Event()
    runner = _runner(grace)
    runner.start_work(lambda _stop: ran.set() or Done())
    time.sleep(SETTLE_S)
    assert not ran.is_set(), "if a background scan starts inside the boot grace then broken"
    grace.end()
    runner.join(timeout_s=5)
    assert ran.is_set(), "if a held scan does not run once the grace ends then broken"


def test_a_scan_stopped_inside_the_grace_never_runs() -> None:
    """[if] a held scan is stopped before the grace ends [then] its work never runs, [else stop]."""
    grace = bg.BootGrace(60.0)
    ran = threading.Event()
    runner = _runner(grace)
    runner.start_work(lambda _stop: ran.set() or Done())
    runner.stop()
    runner.join(timeout_s=5)
    assert not ran.is_set(), "if a scan stopped inside the grace still runs then broken"


def test_a_blocking_scan_does_not_wait_for_the_grace() -> None:
    """[if] the CLI's blocking scan runs inside the grace [then] it runs at once, [else stop]."""
    runner = _runner(bg.BootGrace(60.0))
    started = time.monotonic()
    runner.run_work(lambda _stop: Done())
    assert time.monotonic() - started < 1.0, "if a blocking scan waits for the boot grace then broken"


@pytest.mark.parametrize("module", [grid_quality_scan, audio_quality_scan])
def test_the_apps_scan_runner_holds_for_the_apps_grace(module) -> None:
    """[if] an app's grid or audio runner is built [then] it holds its background scans for that app's grace, [else stop]."""
    grace = bg.BootGrace(60.0)
    runner = module.runner_for(SimpleNamespace(boot_grace=grace))
    assert runner._grace is grace, f"if {module.__name__}.runner_for ignores the app's boot grace then broken"
    unarmed = module.runner_for(SimpleNamespace())
    assert unarmed._grace is bg.NO_GRACE, "if an unarmed app's runner waits for a grace then tests hang"


def test_the_library_jobs_drain_does_not_tick_inside_the_grace(tmp_path: Path, monkeypatch) -> None:
    """[if] the jobs drain starts inside the grace [then] it ticks only once the grace ends, [else stop]."""
    grace = bg.BootGrace(60.0)
    ticks: list[float] = []
    monkeypatch.setattr(library_jobs_autostart, "runner_from_environ", lambda: "dry")
    watcher = library_jobs_autostart.LibraryJobsWatcher(
        state_db=tmp_path / "state.db",
        stems_root=tmp_path,
        data_dir=tmp_path,
        enabled=True,
        interval_s=0.02,
        grace=grace,
    )
    monkeypatch.setattr(watcher, "tick", lambda: ticks.append(time.monotonic()))
    watcher.start()
    try:
        time.sleep(SETTLE_S)
        assert not ticks, "if the library-jobs drain ticks inside the boot grace then broken"
        grace.end()
        deadline = time.monotonic() + 5
        while not ticks and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ticks, "if the library-jobs drain never ticks after the grace ends then broken"
    finally:
        watcher.stop()


def test_the_apps_jobs_drain_is_built_with_the_apps_grace(tmp_path: Path) -> None:
    """[if] the app's jobs drain is built [then] it carries the app's boot grace, [else stop]."""
    from apps.webui.server import app_wiring

    grace = bg.BootGrace(60.0)
    app = SimpleNamespace(
        state=SimpleNamespace(
            state_db_path=str(tmp_path / "state" / "state.db"),
            boot_grace=grace,
            auto_user_jobs=None,
            stem_roots=None,
        )
    )
    watcher = app_wiring._retained_library_jobs_watcher(app)
    assert watcher._grace is grace, "if the app's library-jobs drain ignores the app's boot grace then broken"
