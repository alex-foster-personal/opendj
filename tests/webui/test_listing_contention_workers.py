"""Issue #11328: background library workers yield during track listing."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.library_availability import LibraryAvailabilityWorker
from apps.shared import listing_contention
from apps.shared.state import db as state_db
from apps.webui.server import path_availability_refresh
from apps.webui.server.app import create_app
from apps.webui.server.rb_vendor_pkg import path_index
from apps.webui.server.sqlite_backend import SqliteBackend

from .app_fixtures import _stub_rb_vendor
from .conftest import TEST_HOST_BASE_URL
from .test_rb_availability_budget import _configure_data_dir, _seed_library
from .test_tracks_read_never_waits_on_writer import _indexed_sizes, _wait_until, _writer_lock_held


@contextmanager
def _flush_calls(refresher: path_availability_refresh.PathAvailabilityRefresher) -> Iterator[list[int]]:
    counts: list[int] = []
    original = refresher._flush

    def tracked(paths: list[str]) -> None:
        counts.append(len(paths))
        original(paths)

    refresher._flush = tracked  # type: ignore[method-assign]
    try:
        yield counts
    finally:
        refresher._flush = original  # type: ignore[method-assign]


@pytest.mark.requirement("LIBM-14800")
def test_path_refresh_defers_flush_while_listing_is_active(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] GET /tracks is in flight [then] path-availability-refresh does not flush, [else stop]."""
    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _stub_rb_vendor(monkeypatch)
    _sids, paths = _seed_library(state_db_path, track_count=4)
    refresher = path_availability_refresh.PathAvailabilityRefresher(data_dir=data_dir, state_db_path=state_db_path)
    refresher.start()
    try:
        with _flush_calls(refresher) as flush_sizes:
            refresher.schedule(paths)
            with listing_contention.scope():
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not flush_sizes:
                    time.sleep(0.02)
                assert flush_sizes == [], flush_sizes
            assert _wait_until(lambda: len(flush_sizes) > 0, 5.0), "flush never ran after listing"
    finally:
        refresher.stop()


@pytest.mark.requirement("LIBM-14800")
def test_path_refresh_defers_open_rw_while_listing_is_active(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] GET /tracks is in flight [then] the refresher does not open_rw, [else stop]."""
    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _sids, paths = _seed_library(state_db_path, track_count=2)
    refresher = path_availability_refresh.PathAvailabilityRefresher(data_dir=data_dir, state_db_path=state_db_path)
    namespace = path_index.resolver_namespace(data_dir)
    refresher.start()
    try:
        with listing_contention.scope():
            refresher.record(namespace, [(path, 131, 1_700_000_000_000_000_000) for path in paths])
            refresher._persist_unpersisted()
            assert not _indexed_sizes(state_db_path, data_dir, paths)
        assert _wait_until(lambda: len(_indexed_sizes(state_db_path, data_dir, paths)) == len(paths), 5.0)
    finally:
        refresher.stop()


@pytest.mark.requirement("LIBM-14800")
def test_library_availability_defers_drain_while_listing_is_active(tmp_path: Path) -> None:
    """[if] GET /tracks is in flight [then] library_availability skips its drain, [else stop]."""
    from apps.shared.state import schema as state_schema
    from tests.engine_core.availability_test_support import _stable, _upsert_track

    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    state_db_path = data_dir / "state" / "state.db"
    (data_dir / "path-map.json").write_text('{"entries": []}', encoding="utf-8")
    conn = state_db.open_rw(state_db_path)
    try:
        state_schema.apply_migrations(conn)
        sid = _stable("listing-yield")
        _upsert_track(conn, sid, str(data_dir / "music" / "x.mp3"))
    finally:
        conn.close()

    worker = LibraryAvailabilityWorker(data_dir, batch_size=5)
    seen: list[bool] = []
    worker._drain_once = lambda: seen.append(listing_contention.active())  # type: ignore[method-assign]
    worker.start()
    try:
        worker.request_probe([sid])
        with listing_contention.scope():
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and not seen:
                time.sleep(0.02)
            assert seen == [], seen
        assert _wait_until(lambda: bool(seen), 5.0), "drain never ran after listing ended"
        assert seen[-1] is False
    finally:
        worker.stop()


@pytest.mark.requirement("LIBM-14800")
def test_get_tracks_holds_listing_contention_for_the_handler(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the handler runs [then] listing_contention is active during hydration, [else stop]."""
    from apps.webui.server import rb_vendor

    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _stub_rb_vendor(monkeypatch)
    _seed_library(state_db_path, track_count=2)
    observed: list[bool] = []
    original = rb_vendor.build_track_rows

    def _recording_build_track_rows(*args: object, **kwargs: object) -> list[dict[str, object]]:
        observed.append(listing_contention.active())
        return original(*args, **kwargs)

    monkeypatch.setattr(rb_vendor, "build_track_rows", _recording_build_track_rows)
    app = create_app(
        backend=SqliteBackend(state_db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_db_path),
        mount_frontend=False,
    )
    with TestClient(app, base_url=TEST_HOST_BASE_URL) as client:
        response = client.get("/api/v1/tracks?limit=50")
        assert response.status_code == 200, response.text
    assert observed == [True]


@pytest.mark.requirement("LIBM-14800")
def test_get_tracks_answers_200_while_refresher_defers_writer_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the refresher would open_rw [then] GET /tracks is not 503 STATE_STORE_BUSY, [else stop]."""
    data_dir = tmp_path / "data"
    state_db_path = _configure_data_dir(monkeypatch, data_dir)
    _stub_rb_vendor(monkeypatch)
    sids, paths = _seed_library(state_db_path, track_count=3)
    app = create_app(
        backend=SqliteBackend(state_db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(state_db_path),
        mount_frontend=False,
    )
    namespace = path_index.resolver_namespace(data_dir)
    refresher = path_availability_refresh.PathAvailabilityRefresher(data_dir=data_dir, state_db_path=state_db_path)
    refresher.start()
    try:
        with TestClient(app, base_url=TEST_HOST_BASE_URL) as client, _writer_lock_held(state_db_path):
            refresher.record(namespace, [(path, 131, 1_700_000_000_000_000_000) for path in paths])
            started = time.monotonic()
            response = client.get("/api/v1/tracks?limit=50")
            elapsed = time.monotonic() - started
            assert response.status_code == 200, response.text
            assert elapsed < state_db.DEFAULT_BUSY_TIMEOUT_S / 2
            items = response.json()["items"]
            assert sorted(item["stable_id"] for item in items) == sorted(sids)
    finally:
        refresher.stop()
