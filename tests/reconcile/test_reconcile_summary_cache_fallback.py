"""Issue #12572: the reconcile summary cache when its background scan fails.

A cached read (what the browser asks) never answers 500 for a failed scan.
The failed first scan is pinned in tests/webui/test_reconcile_summary_snapshot.py
(test_a_failed_first_scan_is_named_and_retried); this file adds the refresh cases:
  - if a refresh fails after a good scan then the last known snapshot is
    served with ``refresh_error`` set and its true age, then broken otherwise
  - if a later scan succeeds then ``refresh_error`` clears and the new counts
    are served, then broken otherwise
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server import coverage_cache, rb_vendor
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend, Track
from apps.webui.server.routes import reconcile as reconcile_routes

URL = "/api/v1/reconcile/summary"
CACHED = {"cached": "true"}
ERROR = "RuntimeError: disk I/O error"


class _Clock:
    """A settable clock so snapshot age is exact."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class _Scan:
    """Stands in for the real scan; fails while ``fail`` is set."""

    def __init__(self) -> None:
        self.fail = False
        self.total = 3

    def __call__(self, backend: object) -> dict[str, object]:
        if self.fail:
            raise RuntimeError("disk I/O error")
        return {
            "total_tracks": self.total,
            "total_broken": 1,
            "orphan_broken": 1,
            "playlists": [],
            "availability": None,
            "computed_at": 1234.0,
        }


@pytest.fixture
def jobs() -> list[Callable[[], None]]:
    """Background scans the cache started, held until a test runs them."""
    return []


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def scan(monkeypatch: pytest.MonkeyPatch) -> _Scan:
    """The scan behind the route, swapped for a controllable one."""
    fake = _Scan()
    monkeypatch.setattr(reconcile_routes, "scan_summary", fake)
    return fake


@pytest.fixture
def client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, jobs: list[Callable[[], None]], clock: _Clock
) -> Iterator[TestClient]:
    """An app whose summary cache runs scans only when a test drains ``jobs``."""
    monkeypatch.setattr(rb_vendor, "bulk_rb_meta", lambda stable_ids, **_kwargs: {})
    backend = InMemoryBackend()
    backend.seed_track(Track(stable_id="t-gone", title="Gone", artist="A", file_path=str(tmp_path / "gone.mp3")))
    application: FastAPI = create_app(
        backend=backend, bind_host="127.0.0.1", hostname="test-host", lock_status_fn=lambda: None, mount_frontend=False
    )
    application.include_router(reconcile_routes.router, prefix="/api/v1")
    application.state.reconcile_summary_cache = coverage_cache.CoverageCache(
        max_age_s=reconcile_routes.SUMMARY_MAX_AGE_S,
        clock=clock,
        spawn=jobs.append,
    )
    with TestClient(application) as c:
        yield c


def _run_jobs(jobs: list[Callable[[], None]]) -> None:
    while jobs:
        jobs.pop(0)()


@pytest.mark.requirement("HEALTH-15")
def test_a_failed_refresh_serves_the_last_good_snapshot(
    client: TestClient, jobs: list, clock: _Clock, scan: _Scan
) -> None:
    """[if] a refresh fails after a good summary [then] the last snapshot is served with the error, [else stop]."""
    client.get(URL, params=CACHED)
    _run_jobs(jobs)
    clock.now += reconcile_routes.SUMMARY_MAX_AGE_S + 5
    scan.fail = True
    client.get(URL, params=CACHED)
    _run_jobs(jobs)

    response = client.get(URL, params=CACHED)

    assert response.status_code == 200
    body = response.json()
    assert body["total_tracks"] == 3 and body["total_broken"] == 1
    assert body["refresh_error"] == ERROR
    assert body["age_s"] == reconcile_routes.SUMMARY_MAX_AGE_S + 5


@pytest.mark.requirement("HEALTH-15")
def test_a_successful_scan_after_a_failure_clears_the_error(
    client: TestClient, jobs: list, clock: _Clock, scan: _Scan
) -> None:
    """[if] a summary scan completes [then] new counts are served and refresh_error clears, [else stop]."""
    scan.fail = True
    client.get(URL, params=CACHED)
    _run_jobs(jobs)
    scan.fail = False
    scan.total = 4
    client.get(URL, params=CACHED)
    _run_jobs(jobs)

    response = client.get(URL, params=CACHED)

    assert response.status_code == 200
    body = response.json()
    assert body["total_tracks"] == 4
    assert body["refresh_error"] is None
    assert body["refreshing"] is False
