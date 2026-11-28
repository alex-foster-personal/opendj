"""DJ-app setup admission through the real router, store and worker registry.

[if] a DJ import is invalid or conflicts [then] no job is added, [else stop].
"""

from __future__ import annotations

import os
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
from apps.engine_core.jobs.runner import known_kinds, worker_argv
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
        "apps.adapters.library_import",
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
        "apps.adapters.library_import",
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
