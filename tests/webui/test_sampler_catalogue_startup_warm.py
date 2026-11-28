"""Edge sampler catalogue at start-up: one cold build at a time, warmed by the idle worker once the boot grace ends.

[if] concurrent cold listings build twice or the start-up warm leaves the first listing cold [then] these fail, [else stop].

Regression one-liners:
  - if two threads listing a cold catalogue at once analyse a track twice then broken
  - if a listing after the start-up warm analyses a track or builds a row then broken
  - if a listing inside the boot grace builds before the grace ends then broken
  - if a failing start-up warm raises out of the worker or logs below error level then broken
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.webui.server import boot_grace, sampler_catalogue, sampler_prerender_idle
from apps.webui.server.sampler_catalogue import build_catalogue
from tests.webui.sampler_support import GRID, make_env

REQ = "EDGESAMP-15499"


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    yield from make_env(tmp_path, monkeypatch)


class _EnteringLock:
    """The catalogue lock, announcing each caller that reaches it before it blocks."""

    def __init__(self) -> None:
        self.real = threading.Lock()
        self.entries = 0
        self.second_arrived = threading.Event()

    def __enter__(self) -> None:
        self.entries += 1
        if self.entries == 2:
            self.second_arrived.set()
        self.real.acquire()

    def __exit__(self, *exc: object) -> None:
        self.real.release()


@pytest.mark.requirement(REQ)
def test_if_two_threads_list_a_cold_catalogue_at_once_then_each_track_is_analysed_once(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] two threads list a cold catalogue at once [then] the derivation runs once and both share it, [else stop]."""
    lock = _EnteringLock()
    monkeypatch.setattr(sampler_catalogue._Cache, "lock", lock)
    real_analysis = env.sources.analysis
    second: list[threading.Thread] = []
    results: list[Any] = []

    def run() -> None:
        results.append(build_catalogue(env.request, env.app.state.backend))

    def analysis_holding_the_first_build(request: Any, sid: str) -> Any:
        if not second:  # the first build is mid-derivation: start the second caller and let it reach the lock
            second.append(threading.Thread(target=run))
            second[0].start()
            lock.second_arrived.wait(timeout=10)
        return real_analysis(request, sid)

    monkeypatch.setattr(env.sources, "analysis", analysis_holding_the_first_build)
    run()
    second[0].join(timeout=30)
    assert not second[0].is_alive(), "the second caller never finished"
    assert lock.entries == 2, "the second caller must go through the catalogue lock"
    assert sorted(env.sources.analysis_calls) == sorted(set(env.sources.analysis_calls)), env.sources.analysis_calls
    assert GRID in env.sources.analysis_calls
    assert results[0] is results[1], "the waiting caller must answer the first build's catalogue"


@pytest.mark.requirement(REQ)
def test_if_the_start_up_warm_has_run_then_a_listing_derives_nothing(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the idle worker's start-up warm has run [then] the next listing analyses no track and builds no row, [else stop]."""
    ticks: list[int] = []
    worker = sampler_prerender_idle.SamplerPrerenderIdle(env.app)  # no grace: the warm runs at once
    monkeypatch.setattr(worker, "tick", lambda: (ticks.append(len(env.sources.analysis_calls)), worker._stop.set()))
    worker._run()
    assert ticks and ticks[0] > 0, "the warm must build before the first render pass"
    analysed = list(env.sources.analysis_calls)
    rows: list[str] = []
    real_row = sampler_catalogue._slot_row
    monkeypatch.setattr(sampler_catalogue, "_slot_row", lambda sid, *a: (rows.append(sid), real_row(sid, *a))[1])
    slots = build_catalogue(env.request, env.app.state.backend).slots
    assert slots, "the fixture library must list slots"
    assert env.sources.analysis_calls == analysed
    assert rows == []


@pytest.mark.requirement(REQ)
def test_if_the_start_up_warm_fails_then_it_logs_an_error_and_the_worker_carries_on(
    env: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] the start-up warm build raises [then] it logs at error level and the worker goes on to its passes, [else stop]."""

    def broken(*_: Any) -> Any:
        raise RuntimeError("rekordbox read failed")

    monkeypatch.setattr(sampler_prerender_idle, "build_catalogue", broken)
    worker = sampler_prerender_idle.SamplerPrerenderIdle(env.app)
    ticked: list[bool] = []
    monkeypatch.setattr(worker, "tick", lambda: (ticked.append(True), worker._stop.set()))
    with caplog.at_level(logging.INFO, logger=sampler_prerender_idle.log.name):
        worker._run()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and "warm failed" in r.getMessage()]
    assert errors and errors[0].exc_info is not None, caplog.text
    assert ticked == [True]


@pytest.mark.requirement(REQ)
def test_if_a_listing_arrives_inside_the_boot_grace_then_it_builds_only_after_the_grace_ends(
    env: SimpleNamespace,
) -> None:
    """[if] a listing arrives while the boot grace is active [then] it analyses nothing until the grace ends, [else stop]."""
    grace = boot_grace.BootGrace(3600.0)
    env.app.state.boot_grace = grace
    done = threading.Event()
    listing = threading.Thread(target=lambda: (build_catalogue(env.request, env.app.state.backend), done.set()))
    listing.start()
    assert not done.wait(timeout=1.0), "the listing must wait out the grace"
    assert env.sources.analysis_calls == []
    grace.end()
    listing.join(timeout=30)
    assert done.is_set() and GRID in env.sources.analysis_calls
