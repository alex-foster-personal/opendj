"""DJ-app setup admission through the real router, store and worker registry.

[if] a DJ import is invalid or conflicts [then] no job is added, [else stop].
[if] a valid library import runs through the real JobRunner [then] it succeeds
and every stdout line is the progress protocol, [else stop].
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.adapters.library_import import VENDORS
from apps.adapters.serato import SeratoAdapter
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs.runner import JobRunner, known_kinds, worker_argv
from apps.engine_core.jobs.store import TERMINAL_STATUSES, JobStore
from apps.engine_core.setup import dj_apps
from apps.engine_core.setup.dj_app_jobs import SETUP_DJ_IMPORT_KIND, build_dj_import_argv
from apps.engine_core.setup.jobs import SETUP_IMPORT_KIND, SetupPayloadError
from apps.open_dj import OpenDjLibrary, Playlist, Track

pytestmark = pytest.mark.requirement("DJIMPORT-16625")

ENDPOINT = "/api/v1/setup/import/dj-app"
IMPORT_KINDS = (SETUP_IMPORT_KIND, SETUP_DJ_IMPORT_KIND)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[JobStore]:
    jobs = JobStore(tmp_path / "jobs.db", boot_id="boot-dj-import", owner_pid=os.getpid())
    jobs.recover()
    try:
        yield jobs
    finally:
        jobs.close()


@pytest.fixture
def client(tmp_path: Path, store: JobStore) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(dj_apps.router, prefix="/api/v1")
    app.state.engine_cfg = EngineConfig(data_dir=tmp_path / "data")
    app.state.jobs_store = store
    # No runner: admission tests must never import into the operator's library.
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def serato(tmp_path: Path) -> Path:
    """Synthesized library written in Serato format, outside locked fixtures."""
    target = tmp_path / "DJ library" / "_Serato_"
    library = OpenDjLibrary(
        version="0.1",
        tracks=(Track(track_id="t1", file_path=str(tmp_path / "track.mp3"), title="Song"),),
        playlists=(Playlist(name="warmup", track_ids=("t1",)),),
    )
    SeratoAdapter().write(library, target)
    return target


@pytest.mark.parametrize(
    "overrides",
    [
        {"vendor": "unknown"},
        {"vendor": "serato-history"},
        {"vendor": None},
        {"vendor": []},
        {"vendor": ""},
        {"source": None},
        {"source": 123},
        {"source": ""},
        {"source": "  "},
        {"source": "relative/library"},
        {"source": "~/Music/_Serato_"},
    ],
)
def test_invalid_payload_is_refused_before_enqueue(
    overrides: dict[str, Any],
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    payload = {"vendor": "serato", "source": str(tmp_path / "library"), **overrides}
    with pytest.raises(SetupPayloadError):
        build_dj_import_argv(payload)
    assert client.post(ENDPOINT, json=payload).status_code == 422
    assert store.list() == []


@pytest.mark.parametrize("missing", ["vendor", "source"])
def test_missing_fields_are_refused(
    missing: str,
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    payload = {"vendor": "serato", "source": str(tmp_path / "library")}
    del payload[missing]
    with pytest.raises(SetupPayloadError):
        build_dj_import_argv(payload)
    assert client.post(ENDPOINT, json=payload).status_code == 422
    assert store.list() == []


def test_traversal_is_refused_without_resolving(
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    payload = {"vendor": "serato", "source": str(tmp_path / "child" / ".." / "library")}
    with pytest.raises(SetupPayloadError):
        build_dj_import_argv(payload)
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "setup_payload_invalid"
    assert store.list() == []


@pytest.mark.parametrize("vendor", VENDORS)
def test_registered_builder_preserves_source(vendor: str, tmp_path: Path) -> None:
    source = str(tmp_path / "DJ library")
    assert SETUP_DJ_IMPORT_KIND in known_kinds()
    assert worker_argv(SETUP_DJ_IMPORT_KIND, {"vendor": vendor, "source": source}) == [
        sys.executable,
        "-m",
        "apps.engine_core.setup.dj_app_worker",
        vendor,
        "--source",
        source,
        "--write",
    ]


def test_serato_import_enqueues_registered_worker(
    serato: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    payload = {"vendor": "serato", "source": str(serato)}
    response = client.post(ENDPOINT, json=payload)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["kind"] == SETUP_DJ_IMPORT_KIND
    assert job["status"] == "queued"
    assert job["payload"] == payload
    persisted = store.get(job["id"])
    assert persisted["kind"] == job["kind"]
    assert persisted["payload"] == payload
    assert persisted["status"] == "queued"
    assert persisted["worker_argv"] is None  # Recorded only when a worker actually spawns.
    assert worker_argv(job["kind"], job["payload"]) == [
        sys.executable,
        "-m",
        "apps.engine_core.setup.dj_app_worker",
        "serato",
        "--source",
        str(serato),
        "--write",
    ]


@pytest.mark.parametrize("kind", IMPORT_KINDS)
@pytest.mark.parametrize("status", ["queued", "running", "cancelling"])
def test_live_setup_import_refuses_another_job(
    kind: str,
    status: str,
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    existing = store.enqueue(kind, {})
    if status != "queued":
        store.claim_queued()
        assert store.get(existing["id"])["status"] == "running"
    if status == "cancelling":
        store.begin_cancel(existing["id"])
    response = client.post(ENDPOINT, json={"vendor": "serato", "source": str(tmp_path)})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "setup_import_already_running"
    assert existing["id"] in detail["message"]
    assert status in detail["message"]
    assert len(store.list()) == 1


@pytest.mark.parametrize("kind", IMPORT_KINDS)
@pytest.mark.parametrize("status", sorted(TERMINAL_STATUSES))
def test_terminal_import_and_unrelated_job_do_not_block(
    kind: str,
    status: str,
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    existing = store.enqueue(kind, {})
    store.claim_queued()
    store.finish(existing["id"], status)
    store.enqueue("unrelated", {})
    response = client.post(ENDPOINT, json={"vendor": "serato", "source": str(tmp_path)})
    assert response.status_code == 202, response.text
    assert len(store.list()) == 3


@pytest.mark.parametrize("kind", IMPORT_KINDS)
def test_old_live_import_is_not_hidden_by_list_limit(
    kind: str,
    tmp_path: Path,
    client: TestClient,
    store: JobStore,
) -> None:
    existing = store.enqueue(kind, {})
    # created_at has millisecond precision; make the later page strictly newer.
    time.sleep(0.01)
    for _ in range(201):
        store.enqueue("unrelated", {})
    assert existing["id"] not in {job["id"] for job in store.list()}
    response = client.post(ENDPOINT, json={"vendor": "serato", "source": str(tmp_path)})
    assert response.status_code == 409
    assert existing["id"] in response.json()["detail"]["message"]
    assert len(store.list(limit=-1)) == 202


REPO_ROOT = Path(__file__).resolve().parents[2]
JOB_DEADLINE_S = 120.0
POLL_S = 0.2


def _run_dj_app_worker(source: Path, db: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.engine_core.setup.dj_app_worker",
            "serato",
            "--source",
            str(source),
            "--write",
            "--db",
            str(db),
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def test_dj_app_worker_stdout_is_only_the_progress_protocol(serato: Path, tmp_path: Path) -> None:
    """[if] a valid Serato import is run through the worker [then] stdout is only
    progress JSON and the CLI summary is on stderr, [else stop]."""
    db = tmp_path / "state" / "state.db"
    db.parent.mkdir(parents=True)
    result = _run_dj_app_worker(serato, db)
    assert result.returncode == 0, result.stderr
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert lines, "the worker reported no progress at all"
    for line in lines:
        parsed = json.loads(line)
        assert isinstance(parsed, dict)
        assert isinstance(parsed["progress"], (int, float))
        assert not isinstance(parsed["progress"], bool)
        assert isinstance(parsed["message"], str)
    assert "serato import (write)" in result.stderr
    assert "serato import (write)" not in result.stdout
    progresses = [json.loads(line)["progress"] for line in lines]
    assert progresses[-1] == pytest.approx(1.0)


def test_a_successful_import_finishes_through_the_real_runner(
    serato: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the real JobRunner spawns the DJ-app worker [then] a valid Serato
    import succeeds instead of failing with 'worker line is not JSON', [else stop]."""
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-dj-worker", owner_pid=os.getpid())
    store.recover()
    runner = JobRunner(store, poll_s=0.05)
    try:

        async def _run() -> dict[str, object]:
            await runner.start()
            try:
                job = store.enqueue(SETUP_DJ_IMPORT_KIND, {"vendor": "serato", "source": str(serato)})
                deadline = time.monotonic() + JOB_DEADLINE_S
                while time.monotonic() < deadline:
                    row = store.get(job["id"])
                    if row["status"] in TERMINAL_STATUSES:
                        return row
                    await asyncio.sleep(POLL_S)
                raise AssertionError(f"job {job['id']} was still {row['status']} after {JOB_DEADLINE_S}s")
            finally:
                await runner.stop()

        finished = asyncio.run(_run())
        assert finished["status"] == "succeeded", finished.get("error")
        assert finished["progress"] == pytest.approx(1.0)
    finally:
        store.close()
