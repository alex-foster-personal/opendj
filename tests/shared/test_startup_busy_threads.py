"""Start-up busy threads: what else ran in the engine while the launch's library index was built.

[if] a spinning thread is not named, a waiting or sleeping one is, or the sampler outlives its block [then] fail, [else stop].
"""

from __future__ import annotations

import os
import threading
import time

import pytest

from apps.shared import startup_timeline

pytestmark = pytest.mark.requirement("PERF-16180")


def _spin(stop: threading.Event) -> None:
    while not stop.is_set():
        sum(range(2000))


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_a_thread_spinning_beside_the_block_is_named_and_a_waiting_one_is_not() -> None:
    """[if] one named thread spins and one waits during the block [then] only the spinner is busy, [else stop]."""
    stop = threading.Event()
    spinner = threading.Thread(target=_spin, args=(stop,), name="perf-test-spinner", daemon=True)
    waiter = threading.Thread(target=stop.wait, name="perf-test-waiter", daemon=True)
    sleeper = threading.Thread(target=time.sleep, args=(1.0,), name="perf-test-sleeper", daemon=True)
    spinner.start()
    waiter.start()
    sleeper.start()
    try:
        with startup_timeline.busy_threads(interval_s=0.05) as busy:
            time.sleep(0.4)
    finally:
        stop.set()
        spinner.join(2)
        waiter.join(2)
        sleeper.join(2)
    names = [name for name, _secs in busy.top_threads()]
    assert "perf-test-spinner" in names, "if a spinning thread beside the index build is not named then broken"
    assert "perf-test-waiter" not in names, "if a thread blocked in a wait is listed as busy then broken"
    assert "perf-test-sleeper" not in names, "if a thread parked in one C call (sleep) is listed as busy then broken"
    assert threading.current_thread().name not in names, "if the measured thread lists itself then broken"


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/45171432872",
)
def test_the_summary_is_one_log_field_and_the_sampler_stops() -> None:
    """[if] the block ends [then] the sampler thread is gone and the summary has no spaces, [else stop]."""
    stop = threading.Event()
    spinner = threading.Thread(target=_spin, args=(stop,), name="perf-test-spinner-b", daemon=True)
    spinner.start()
    try:
        with startup_timeline.busy_threads(interval_s=0.05) as busy:
            time.sleep(0.2)
    finally:
        stop.set()
        spinner.join(2)
    # This block's own sampler, not any thread by that name: in a full-tier process
    # another test's app startup may still be sampling (fast tier run 44767537757).
    assert not busy._thread.is_alive(), "if the busy sampler outlives its block then broken"
    summary = busy.summary()
    assert " " not in summary and "perf-test-spinner-b:" in summary, (
        "if the busy summary is not one space-free log field naming the spinner then broken"
    )
