"""Setup import completion must invalidate the library over the events bus."""

from __future__ import annotations

import os
import sqlite3
import shutil
import struct
import time
import wave
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.app import _register_job_kinds
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.api import router as jobs_router
from apps.engine_core.jobs.runner import JobRunner
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.setup import detect
from apps.engine_core.setup.api import router as setup_router
from apps.shared.events import set_hub
from apps.shared.state import db as state_db
from apps.webui.server.coverage_cache import CoverageCache
from apps.webui.server.routes import reconcile as reconcile_routes
from apps.webui.server.routes.reconcile import SUMMARY_MAX_AGE_S
from apps.webui.server.sqlite_backend import make_backend
from tests.engine_core.conftest import build_identity
from tests.engine_core.test_emit_points import RecordingHub
from tests.engine_core.test_setup_worker import JOB_DEADLINE_S, POLL_S

TRACKS_INVALIDATION = ("library.changed", {"kind": "tracks", "ids": []})


def _write_wav(path: Path, seconds: float = 0.1) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(44100 * seconds)
    with wave.open(str(path), "w") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(44100)
        handle.writeframes(struct.pack("<" + "h" * frames, *([0] * frames)))
    return path


@pytest.fixture
def library(tmp_path: Path) -> Path:
    root = tmp_path / "library"
    _write_wav(root / "one.wav")
    _write_wav(root / "two.wav")
    _write_wav(root / "three.wav")
    return root


@pytest.fixture
def empty_data_dir(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    (target / "state").mkdir(parents=True)
    return target


@pytest.fixture
def hub() -> Iterator[RecordingHub]:
    recorder = RecordingHub()
    set_hub(recorder)
    yield recorder
    set_hub(None)


@pytest.fixture
def reconcile_jobs() -> list[Callable[[], None]]:
    return []


@pytest.fixture
def live_client(
    empty_data_dir: Path,
    tmp_path: Path,
    hub: RecordingHub,
    reconcile_jobs: list[Callable[[], None]],
) -> Iterator[TestClient]:
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-library-changed", owner_pid=os.getpid())
    store.recover()
    runner = JobRunner(store, poll_s=0.05)

    @asynccontextmanager
    async def _lifespan(app: FastAPI):
        await runner.start()
        try:
            yield
        finally:
            await runner.stop()

    app = FastAPI(lifespan=_lifespan)
    state_path = empty_data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    app.state.backend = make_backend(state_path)
    app.state.reconcile_summary_cache = CoverageCache(
        max_age_s=SUMMARY_MAX_AGE_S,
        spawn=reconcile_jobs.append,
    )
    app.include_router(setup_router, prefix="/api/v1")
    app.include_router(jobs_router, prefix="/api/v1")
    app.include_router(reconcile_routes.router, prefix="/api/v1")
    app.state.engine_cfg = EngineConfig(data_dir=empty_data_dir)
    app.state.jobs_store = store
    app.state.jobs_runner = runner
    app.state.build_identity = build_identity("payload")
    _register_job_kinds(app)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        store.close()


def _await_terminal(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + JOB_DEADLINE_S
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed", "cancelled", "unknown"}:
            return job
        time.sleep(POLL_S)
    raise AssertionError(f"job {job_id} was still {job['status']} after {JOB_DEADLINE_S}s")


def _drain_reconcile_jobs(jobs: list[Callable[[], None]]) -> None:
    while jobs:
        jobs.pop(0)()


def _cached_summary(client: TestClient) -> dict:
    return client.get("/api/v1/reconcile/summary?cached=true").json()


@pytest.mark.requirement("SETUP-18")
def test_folder_import_success_publishes_library_changed_tracks(
    live_client: TestClient,
    library: Path,
    hub: RecordingHub,
) -> None:
    """[if] setup import succeeds [then] library.changed tracks, [else stop]."""
    assert live_client.get("/api/v1/setup/status").json()["library_empty"]

    job_id = live_client.post(
        "/api/v1/setup/import/folder",
        json={"folders": [str(library)]},
    ).json()["id"]
    finished = _await_terminal(live_client, job_id)
    assert finished["status"] == "succeeded", finished.get("error")
    assert TRACKS_INVALIDATION in hub.events


@pytest.mark.requirement("HEALTH-5862")
def test_folder_import_refreshes_cached_reconcile_summary(
    live_client: TestClient,
    library: Path,
    hub: RecordingHub,
    reconcile_jobs: list[Callable[[], None]],
) -> None:
    """[if] folder import of 3 tracks completes [then] cached summary total_tracks is 3, [else stop]."""
    _cached_summary(live_client)
    _drain_reconcile_jobs(reconcile_jobs)
    pre = _cached_summary(live_client)
    assert pre["total_tracks"] == 0
    pre_computed_at = pre["computed_at"]
    assert pre_computed_at is not None

    job_id = live_client.post(
        "/api/v1/setup/import/folder",
        json={"folders": [str(library)]},
    ).json()["id"]
    finished = _await_terminal(live_client, job_id)
    assert finished["status"] == "succeeded", finished.get("error")
    assert TRACKS_INVALIDATION in hub.events

    warming = _cached_summary(live_client)
    assert warming["total_tracks"] is None
    assert warming["computed_at"] is None
    assert warming["refreshing"] is True

    _drain_reconcile_jobs(reconcile_jobs)
    post = _cached_summary(live_client)
    assert post["total_tracks"] == 3
    assert post["availability"]["present"] == 3
    assert post["computed_at"] is not None
    assert post["computed_at"] > pre_computed_at
    assert post["refreshing"] is False

    jobs_before = len(reconcile_jobs)
    again = _cached_summary(live_client)
    assert len(reconcile_jobs) == jobs_before
    assert again["total_tracks"] == 3


def _write_plain_sqlite(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE IF NOT EXISTS djmdContent (ID TEXT)")
    conn.commit()
    conn.close()


@pytest.mark.requirement("SETUP-12782")
def test_setup_import_sets_refresh_decrypt_when_plain_copy_is_stale(
    live_client: TestClient,
    empty_data_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] POST /setup/import with stale plain [then] payload refreshes, [else stop]."""
    rb_dir = tmp_path / "rekordbox"
    rb_dir.mkdir()
    live = rb_dir / "master.db"
    _write_plain_sqlite(live)
    now = time.time()
    os.utime(live, (now, now))
    monkeypatch.setattr("apps.shared.platform_paths.rekordbox_app_dir", lambda: rb_dir)
    plain = empty_data_dir / detect.PLAIN_COPY_NAME
    _write_plain_sqlite(plain)
    os.utime(plain, (now - 120.0, now - 120.0))
    job = live_client.post("/api/v1/setup/import", json={}).json()
    assert job["payload"]["refresh_decrypt"] is True


def test_failed_import_does_not_publish_tracks_invalidation(
    live_client: TestClient,
    tmp_path: Path,
    hub: RecordingHub,
) -> None:
    job_id = live_client.post(
        "/api/v1/setup/import",
        json={"source": str(tmp_path / "definitely-not-here.db")},
    ).json()["id"]
    finished = _await_terminal(live_client, job_id)
    assert finished["status"] == "failed"
    assert detect.CODE_REKORDBOX_NOT_FOUND in finished["error"]
    assert TRACKS_INVALIDATION not in hub.events
