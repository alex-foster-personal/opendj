"""A stems job reports what it MADE, over the songs the enrich card counts.

Wed 7 Oct 2026, silver: the card said "Stems: 1,042 separated, 3 not yet",
the maintainer pressed Separate, and a ``stems.separate`` job with ``scope: pending``
ended "succeeded", message "done", in 7.5 s. The card still said 3 not yet,
and the worker's stderr was nowhere to be found.

Everything here runs the production path: a real state.db built through the
real migrations, real audio and bundle files on disk, the real ``JobStore``
and ``JobRunner``, the REAL worker scripts (``stems_r2_first_worker.py``,
``stems_local_worker.py``) forked as subprocesses, and the real HTTP routes.
Nothing is substituted. The environment the worker inherits is set the way a
user's install sets it: the CloudSync mode, a feature-flag file and the
machine-tier preference, all real files the production readers read.

Regression lines (each is one assertion below):
  - if a job asked for N songs with no way to separate them ends anything but
    failed, naming why, then broken
  - if a job whose worker exits 0 is reported succeeded while a requested
    bundle does not validate then broken
  - if a job that leaves some bundles and not others is not reported partial
    with counts then broken
  - if the card's "not yet" and the job's target count differ on one library
    then broken
  - if a succeeded job's worker stderr cannot be read back from GET /jobs/{id}
    then broken

[if] a stems job ends succeeded without every bundle validating [then] fail, [else stop].

[if] a stems job ends succeeded without every bundle validating [then] fail, [else stop].

-Claude
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs import api as jobs_api
from apps.engine_core.jobs.runner import (
    JobRunner,
    register_outcome_check,
    register_worker,
    unregister_worker,
)
from apps.engine_core.jobs.store import JobStore
from apps.engine_core.stems_wiring import stems_outcome_check, wire_stems_truth
from apps.stems import job as stems_job
from apps.stems.selection import library_buckets
from apps.webui.server.routes import enrich as enrich_routes
from apps.webui.server.stems_scope import pending_stems_scope
from tests.health_lights import fixtures as fx
from tests.health_lights.conftest import Library

pytestmark = pytest.mark.requirement("STEM-5839")

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
RUN_TIMEOUT_S: float = 120.0
TERMINAL: frozenset[str] = frozenset({"succeeded", "failed", "cancelled", "unknown"})


# -----------------------------------------------------------------------------
# helpers
# -----------------------------------------------------------------------------
def _install_env(monkeypatch: pytest.MonkeyPatch, data_dir: Path, *, local_stems: bool) -> None:
    """The environment an installed, local-policy app gives its workers."""
    monkeypatch.setenv("MDT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MUSIC_DJ_CLOUDSYNC_MODE", "local")
    monkeypatch.setenv("PYTHONPATH", str(REPO_ROOT))
    flags = data_dir / "feature-flags-under-test.json"
    flags.write_text(json.dumps({"local_stems.executor": local_stems}), encoding="utf-8")
    monkeypatch.setenv("MDT_FEATURE_FLAGS_FILE", str(flags))
    prefs = data_dir / "state" / "ui-prefs.json"
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps({"perf_tier": "standard"}), encoding="utf-8")


def _seed(state_db: Path, stable_id: str, path: str, *, title: str | None = None) -> None:
    conn = sqlite3.connect(state_db)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, "
            "duration_ms, file_path, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (stable_id, "inferred", title or f"t-{stable_id}", '["Artist"]', 200_000, path, fx.STAMP, fx.STAMP),
        )
        conn.commit()
    finally:
        conn.close()


def _corrupt_bundle(root: Path, stable_id: str) -> Path:
    """A bundle the player refuses: the manifest is there, a stem it names is not.

    Exactly what a copy or a hydration cut off part way leaves behind. The
    cheap manifest probe (has_bundle) calls it present. load_stem_bundle does
    not, and neither worker may skip it.
    """
    bundle = fx.write_stem_bundle(root, stable_id)
    (bundle / "instrumental.wav").unlink()
    return bundle


def _exit_zero_worker(app: FastAPI) -> None:
    """A process that exits 0 and writes nothing.

    The outcome checks need an exit-0 claim against a bundle the player
    refuses. The real local worker no longer supplies that claim: a leftover
    manifest is not fresh, so it would try to separate.
    """
    register_worker(
        stems_job.JOB_KIND,
        lambda _payload: [sys.executable, "-c", "raise SystemExit(0)"],
    )
    roots = tuple(app.state.stem_roots)
    register_outcome_check(stems_job.JOB_KIND, stems_outcome_check(lambda _job: roots))


def _r2_first_kind(data_dir: Path, app: FastAPI) -> None:
    """The kind as the engine registers it, with the R2-first worker forced.

    ``build_argv`` picks the R2-first worker only when a hydration source is
    armed; this library has none, so the argv is built by the same function
    the engine calls on that branch.
    """
    register_worker(
        stems_job.JOB_KIND,
        lambda payload: stems_job._r2_first_argv(
            payload["stable_ids"], tier="LOCAL", data_dir=data_dir, executor="local"
        ),
    )
    roots = tuple(app.state.stem_roots)
    register_outcome_check(stems_job.JOB_KIND, stems_outcome_check(lambda _job: roots))


def _drive(store: JobStore, job_id: str) -> dict[str, Any]:
    async def _go() -> dict[str, Any]:
        runner = JobRunner(store, poll_s=0.05)
        await runner.start()
        try:
            waited = 0.0
            while waited < RUN_TIMEOUT_S:
                row = store.get(job_id)
                if row["status"] in TERMINAL:
                    return row
                await asyncio.sleep(0.1)
                waited += 0.1
            raise AssertionError(f"job {job_id} never went terminal in {RUN_TIMEOUT_S}s")
        finally:
            await runner.stop()

    return asyncio.run(_go())


def _job_detail(store: JobStore, job_id: str) -> dict[str, Any]:
    """GET /api/v1/jobs/{id}, through the real router and response model."""
    app = FastAPI()
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    with TestClient(app) as client:
        response = client.get(f"/api/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def store(tmp_path: Path) -> Iterator[JobStore]:
    opened = JobStore(tmp_path / "jobs.db", boot_id="boot-truth", owner_pid=os.getpid())
    opened.recover()
    yield opened
    opened.close()


@pytest.fixture
def unregister() -> Iterator[None]:
    yield
    unregister_worker(stems_job.JOB_KIND)


# -----------------------------------------------------------------------------
# a job that cannot make what it was asked for
# -----------------------------------------------------------------------------
def test_no_compute_ends_failed_and_names_why(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    _install_env(monkeypatch, library.data_dir, local_stems=False)
    ids = ["s1", "s2", "s3"]
    for sid in ids:
        fx.seed_track(library.state_db, sid, str(fx.audio_file(library.music, f"{sid}.mp3")))
    _r2_first_kind(library.data_dir, library.app)

    job = _drive(store, store.enqueue(stems_job.JOB_KIND, {"stable_ids": ids})["id"])

    assert job["status"] == "failed", "if no compute ends anything but failed then broken"
    assert job["message"] == "no stems made: 0 of 3 songs have stems"
    assert "cannot be separated on this Mac" in job["error"]
    assert "local_stems.executor is off" in job["error"], job["error"]
    assert job["outcome"]["expected"] == 3 and job["outcome"]["present"] == 0


# -----------------------------------------------------------------------------
# exit 0 is a claim; the bundles are the measurement
# -----------------------------------------------------------------------------
@pytest.mark.requirement("STEM-5839b")
def test_exit_zero_with_valid_bundles_succeeds_and_keeps_stderr(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] a succeeded job's stderr is not on GET /jobs/{id} [then] fail, [else stop]."""
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    fx.seed_track(library.state_db, "ok1", str(fx.audio_file(library.music, "ok1.mp3")))
    fx.write_stem_bundle(library.stems, "ok1")
    _r2_first_kind(library.data_dir, library.app)

    job = _drive(store, store.enqueue(stems_job.JOB_KIND, {"stable_ids": ["ok1"]})["id"])

    assert job["status"] == "succeeded", job
    assert job["message"] == "1 of 1 songs now have stems"
    detail = _job_detail(store, job["id"])
    assert detail["outcome"]["verdict"] == "complete"
    assert any("[stems-local]" in line for line in detail["stderr_tail"] or []), (
        f"if a succeeded job's worker stderr cannot be read back then broken: {detail['stderr_tail']!r}"
    )


def test_exit_zero_without_a_valid_bundle_is_not_success(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] exit 0 leaves an invalid bundle [then] the job fails, [else stop]."""
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    fx.seed_track(library.state_db, "bad1", str(fx.audio_file(library.music, "bad1.mp3")))
    _corrupt_bundle(library.stems, "bad1")
    _exit_zero_worker(library.app)

    job = _drive(store, store.enqueue(stems_job.JOB_KIND, {"stable_ids": ["bad1"]})["id"])

    assert job["status"] == "failed", "if exit 0 with a bundle that does not validate is success then broken"
    assert job["message"] == "no stems made: 0 of 1 songs have stems"
    assert "exited 0 but 1 requested bundle(s)" in job["error"]
    assert job["outcome"]["missing_ids"] == ["bad1"]


def test_some_bundles_and_not_others_is_partial_with_counts(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    for sid in ("good", "bad"):
        fx.seed_track(library.state_db, sid, str(fx.audio_file(library.music, f"{sid}.mp3")))
    fx.write_stem_bundle(library.stems, "good")
    _corrupt_bundle(library.stems, "bad")
    _exit_zero_worker(library.app)

    job = _drive(store, store.enqueue(stems_job.JOB_KIND, {"stable_ids": ["good", "bad"]})["id"])

    assert job["status"] == "failed"
    assert job["message"] == "partial: 1 of 2 songs have stems", job["message"]
    assert job["outcome"] == {
        "unit": "songs",
        "expected": 2,
        "present": 1,
        "missing": 1,
        "missing_ids": ["bad"],
        "verdict": "partial",
    }


# -----------------------------------------------------------------------------
# the card and the job count the same songs (STEM-58)
# -----------------------------------------------------------------------------
@pytest.mark.requirement("STEM-5839c")
def test_the_cards_not_yet_is_the_jobs_target_set(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] the card's not-yet and the job's targets differ [then] fail, [else stop].

    Five ways a row and a song disagree, on one library.

    a1, a2   two rows, one file           -> ONE pending song
    b1, b2   one song by title+artist+len -> done, b1 has a bundle
    c        manifest naming a missing stem -> pending (the card validates)
    d        tracks.file_path is stale, this Mac's location row is right
                                           -> pending (the card resolves it)
    e        no audio anywhere             -> outside the denominator
    """
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    monkeypatch.setenv("MDT_STEM_WORKER_PYTHON", sys.executable)
    shared = fx.audio_file(library.music, "a.mp3")
    _seed(library.state_db, "a1", str(shared))
    _seed(library.state_db, "a2", str(shared))
    _seed(library.state_db, "b1", str(fx.audio_file(library.music, "b1.mp3")), title="Same Song")
    _seed(library.state_db, "b2", str(fx.audio_file(library.music, "b2.mp3")), title="Same Song")
    fx.write_stem_bundle(library.stems, "b1")
    _seed(library.state_db, "c", str(fx.audio_file(library.music, "c.mp3")))
    _corrupt_bundle(library.stems, "c")
    real_d = fx.audio_file(library.music / "moved", "d.mp3")
    _seed(library.state_db, "d", str(library.music / "old-place" / "d.mp3"))
    fx.claim_here(library.state_db, "d", real_d)
    _seed(library.state_db, "e", str(library.music / "gone" / "e.mp3"))

    app = library.client.app
    app.include_router(enrich_routes.router, prefix="/api/v1")
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.engine_cfg = EngineConfig(data_dir=library.data_dir)
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)

    card = library.client.get("/api/v1/enrich/summary").json()["stems"]
    enqueued = library.client.post(
        "/api/v1/jobs",
        json={"kind": stems_job.JOB_KIND, "payload": {"scope": "pending", "tier": "LOCAL"}},
    )
    assert enqueued.status_code == 201, enqueued.text
    targets = enqueued.json()["payload"]["stable_ids"]

    assert card["not_yet"] == 3, card
    assert len(targets) == card["not_yet"], "if the card's not-yet and the job's target count differ then broken"
    assert set(targets) == {"a1", "c", "d"}
    assert enqueued.json()["payload"]["resolved_from"]["pending"] == 3
    plan_scope = pending_stems_scope(app)
    assert plan_scope.pending_ids() == targets

    # Control: the definition the job used to resolve on its own disagrees on
    # this very library, which is how a scope job could finish "done" while
    # the card still showed songs not yet.
    old_pending = set(library_buckets(library.data_dir).pending_ids())
    assert old_pending != set(targets), old_pending
    assert "d" not in old_pending and "c" not in old_pending


@pytest.mark.requirement("STEM-5839d")
def test_local_worker_does_not_treat_a_corrupt_manifest_as_fresh(tmp_path: Path) -> None:
    """[if] a manifest remains but a stem is missing [then] not fresh, [else stop]."""
    from apps.stems.artifacts import StemArtifactError, load_stem_bundle
    from apps.stems.selection import has_bundle
    from scripts.stems_local_worker import _bundle_fresh

    root = tmp_path / "stems"
    bundle = _corrupt_bundle(root, "cut1")
    assert (bundle / "manifest.json").is_file()
    assert not (bundle / "instrumental.wav").exists()
    assert has_bundle("cut1", root) is True
    with pytest.raises(StemArtifactError):
        load_stem_bundle("cut1", roots=(root,))
    assert _bundle_fresh("cut1", (root,)) is False

    fx.write_stem_bundle(root, "ok1")
    load_stem_bundle("ok1", roots=(root,))
    assert _bundle_fresh("ok1", (root,)) is True
    assert _bundle_fresh("missing1", (root,)) is False


def test_a_scope_with_nothing_pending_is_refused_not_queued(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    fx.seed_track(library.state_db, "done1", str(fx.audio_file(library.music, "done1.mp3")))
    fx.write_stem_bundle(library.stems, "done1")
    app = library.client.app
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.engine_cfg = EngineConfig(data_dir=library.data_dir)
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    monkeypatch.setenv("MDT_STEM_WORKER_PYTHON", sys.executable)
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)

    response = library.client.post(
        "/api/v1/jobs",
        json={"kind": stems_job.JOB_KIND, "payload": {"scope": "pending", "tier": "LOCAL"}},
    )

    assert response.status_code == 409, response.text
    assert "no songs need stems" in response.json()["detail"]
    assert store.list() == [], "if an empty scope still queues a job then broken"


def test_a_scope_for_another_data_dir_is_refused(
    library: Library,
    store: JobStore,
    monkeypatch: pytest.MonkeyPatch,
    unregister: None,
    tmp_path: Path,
) -> None:
    """[if] a scope job names another library's data_dir [then] fail, [else stop]."""
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))
    app = library.client.app
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    monkeypatch.setenv("MDT_STEM_WORKER_PYTHON", sys.executable)
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    response = library.client.post(
        "/api/v1/jobs",
        json={
            "kind": stems_job.JOB_KIND,
            "payload": {"scope": "pending", "tier": "LOCAL", "data_dir": str(elsewhere)},
        },
    )

    assert response.status_code == 400, response.text
    assert "explicit stable_ids" in response.json()["detail"]
    assert store.list() == [], "if a scope for another library still queues a job then broken"


def test_an_empty_scope_is_409_even_when_the_worker_would_refuse(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] an empty scope is refused by worker preflight not 409 [then] fail, [else stop]."""
    _install_env(monkeypatch, library.data_dir, local_stems=False)
    fx.seed_track(library.state_db, "done1", str(fx.audio_file(library.music, "done1.mp3")))
    fx.write_stem_bundle(library.stems, "done1")
    app = library.client.app
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.engine_cfg = EngineConfig(data_dir=library.data_dir)
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    monkeypatch.setenv("MDT_STEM_WORKER_PYTHON", sys.executable)
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)

    response = library.client.post(
        "/api/v1/jobs",
        json={"kind": stems_job.JOB_KIND, "payload": {"scope": "pending", "tier": "LOCAL"}},
    )

    assert response.status_code == 409, response.text
    assert "no songs need stems" in response.json()["detail"]
    assert store.list() == [], "if an empty scope still queues a job then broken"


# -----------------------------------------------------------------------------
# an installed app's existing jobs.db gains the new columns (STEM-60)
# -----------------------------------------------------------------------------
_PRE_STEM_60_JOBS_TABLE: str = """
CREATE TABLE jobs (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
  status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, message TEXT, error TEXT,
  attempt INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, started_at TEXT,
  finished_at TEXT, owner_pid INTEGER, owner_boot_id TEXT NOT NULL, worker_pid INTEGER,
  worker_pgid INTEGER, worker_argv TEXT, worker_started_at REAL, external_ref TEXT
);
INSERT INTO jobs (id, kind, payload, status, created_at, owner_boot_id)
VALUES ('old-row', 'stems.separate', '{"scope": "pending"}', 'succeeded', '2026-10-07T13:41:24Z', 'old-boot');
"""


@pytest.mark.requirement("STEM-5839b")
def test_an_existing_jobs_db_gains_the_columns_and_old_rows_read_null(tmp_path: Path) -> None:
    """[if] an old jobs.db opens without the new columns [then] fail, [else stop]."""
    db_path = tmp_path / "jobs.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(_PRE_STEM_60_JOBS_TABLE)
    conn.close()

    opened = JobStore(db_path, boot_id="boot-new", owner_pid=os.getpid())
    try:
        old = opened.get("old-row")
        columns = {row[1] for row in sqlite3.connect(db_path).execute("PRAGMA table_info(jobs)")}
    finally:
        opened.close()

    assert {"stderr_tail", "outcome"} <= columns, columns
    assert old["stderr_tail"] is None and old["outcome"] is None
    assert old["status"] == "succeeded", "if opening rewrites an old row's verdict then broken"


def test_an_alternate_data_dir_job_is_measured_only_in_that_library(library: Library, tmp_path: Path) -> None:
    """[if] another library's bundle credits an alternate data_dir job [then] fail, [else stop]."""
    from apps.engine_core.stems_wiring import _roots_for_job

    fx.write_stem_bundle(library.stems, "shared-id")
    elsewhere = tmp_path / "elsewhere"
    job = {"kind": stems_job.JOB_KIND, "payload": {"stable_ids": ["shared-id"], "data_dir": str(elsewhere)}}
    check = stems_outcome_check(lambda j: _roots_for_job(library.app, j))

    verdict = check(job, 0, [])

    assert all(str(root).startswith(str(elsewhere)) for root in _roots_for_job(library.app, job))
    assert verdict.status == "failed", "if the engine library's bundle credits another library then broken"
    assert verdict.detail["missing_ids"] == ["shared-id"]


def test_two_runners_measure_their_own_stem_roots(tmp_path: Path, unregister: None) -> None:
    """[if] a second runner's stem roots measure the first job [then] fail, [else stop]."""
    root_a = tmp_path / "roots-a"
    root_b = tmp_path / "roots-b"
    fx.write_stem_bundle(root_a, "only-a")
    fx.write_stem_bundle(root_b, "only-b")
    app_a = FastAPI()
    app_b = FastAPI()
    app_a.state.stem_roots = (root_a,)
    app_b.state.stem_roots = (root_b,)
    store_a = JobStore(tmp_path / "jobs-a.db", boot_id="boot-a", owner_pid=os.getpid())
    store_b = JobStore(tmp_path / "jobs-b.db", boot_id="boot-b", owner_pid=os.getpid())
    runner_a = JobRunner(store_a, poll_s=0.05)
    runner_b = JobRunner(store_b, poll_s=0.05)
    # B is wired second. A process-global closure would now close over B.
    wire_stems_truth(app_a, runner_a)
    wire_stems_truth(app_b, runner_b)
    register_worker(
        stems_job.JOB_KIND,
        lambda _payload: [sys.executable, "-c", "raise SystemExit(0)"],
    )
    payload = {"stable_ids": ["only-a", "only-b"]}
    job_a = store_a.enqueue(stems_job.JOB_KIND, payload)["id"]
    job_b = store_b.enqueue(stems_job.JOB_KIND, payload)["id"]

    async def _until(store: JobStore, job_id: str) -> dict[str, Any]:
        waited = 0.0
        while waited < RUN_TIMEOUT_S:
            row = store.get(job_id)
            if row["status"] in TERMINAL:
                return row
            await asyncio.sleep(0.05)
            waited += 0.05
        raise AssertionError(f"job {job_id} never went terminal: {store.get(job_id)}")

    async def _go() -> tuple[dict[str, Any], dict[str, Any]]:
        await runner_a.start()
        await runner_b.start()
        try:
            return await _until(store_a, job_a), await _until(store_b, job_b)
        finally:
            await runner_a.stop()
            await runner_b.stop()

    try:
        row_a, row_b = asyncio.run(_go())
    finally:
        store_a.close()
        store_b.close()

    assert row_a["outcome"] is not None, row_a
    assert row_a["outcome"]["missing_ids"] == ["only-b"], row_a
    assert row_a["outcome"]["present"] == 1, row_a
    assert row_b["outcome"] is not None, row_b
    assert row_b["outcome"]["missing_ids"] == ["only-a"], row_b
    assert row_b["outcome"]["present"] == 1, row_b


def test_remote_library_mode_writes_the_crate_the_card_reads(tmp_path: Path) -> None:
    """[if] remote mode still writes under data_dir/state/stems [then] fail, [else stop]."""
    from apps.engine_core.stems_wiring import _roots_for_job

    crate = tmp_path / "crate"
    data_dir = tmp_path / "library"
    environ = {"MDT_LIBRARY_MODE": "remote", "MDT_CRATE_ROOT": str(crate)}
    write_root = stems_job.stems_root(data_dir, environ=environ)
    measure = stems_job.stems_measure_roots(data_dir, environ=environ)
    demucs = crate / "derived" / "stems" / "demucs4"

    assert write_root == demucs, write_root
    assert measure[0] == demucs, measure
    assert all(not str(root).startswith(str(data_dir)) for root in measure), measure

    # The process env stays local (conftest). A data_dir job is measured
    # where this process's worker would write, which is state/stems.
    job = {"payload": {"data_dir": str(data_dir), "stable_ids": ["song-a"]}}
    local_roots = _roots_for_job(FastAPI(), job)
    assert local_roots == stems_job.stems_measure_roots(data_dir)
    assert local_roots[0] == data_dir / "state" / "stems"


def test_a_nonzero_exit_after_complete_bundles_is_worker_failed(tmp_path: Path) -> None:
    """[if] a finished bundle is reported as no stems made [then] fail, [else stop]."""
    root = tmp_path / "stems"
    fx.write_stem_bundle(root, "song-a")
    verdict = stems_job.verify_outcome(
        {"payload": {"stable_ids": ["song-a"]}},
        1,
        ["error: separator closed after the last track"],
        roots=(root,),
    )

    assert verdict.status == "failed", verdict.status
    assert verdict.message == "worker failed: 1 of 1 songs have stems", verdict.message
    assert "no stems made" not in (verdict.error or "")


def test_legacy_scope_only_queued_row_fails_without_a_worker(store: JobStore, unregister: None) -> None:
    """if a leftover {scope: pending} row spawned a worker then a paid batch could run and still fail"""
    with pytest.raises(stems_job.StemsJobPayloadError, match="not resolved to stable_ids") as caught:
        argv = stems_job.build_argv({"scope": "pending"})
        raise AssertionError(f"build_argv returned argv: {argv!r}")
    assert "no worker was started" in str(caught.value)

    register_worker(stems_job.JOB_KIND, stems_job.build_argv)
    job_id = store.enqueue(stems_job.JOB_KIND, {"scope": "pending"})["id"]
    job = _drive(store, job_id)

    assert job["status"] == "failed"
    error = job["error"] or ""
    assert "not resolved to stable_ids" in error
    assert "no worker was started" in error
    assert job["worker_pid"] is None
    assert job["worker_argv"] is None

    store.reenqueue(job_id)
    again = _drive(store, job_id)
    assert again["status"] == "failed"
    assert again["worker_pid"] is None
    assert again["worker_argv"] is None


# -----------------------------------------------------------------------------
# overlapping pending scope is refused; Modal rechecks frozen ids (STEM-61)
# -----------------------------------------------------------------------------
_SCOPE_PENDING: dict[str, Any] = {
    "kind": stems_job.JOB_KIND,
    "payload": {"scope": "pending", "tier": "LOCAL"},
}


def _arm_jobs_api(
    library: Library,
    store: JobStore,
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_runner: bool = False,
) -> None:
    """Production jobs route on the real-library harness, local-stems gate open."""
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    monkeypatch.setenv("MDT_STEM_WORKER_PYTHON", sys.executable)
    app = library.client.app
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.jobs_store = store
    app.state.engine_cfg = EngineConfig(data_dir=library.data_dir)
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    if with_runner:
        app.state.jobs_runner = JobRunner(store, poll_s=0.05)
    register_worker(stems_job.JOB_KIND, stems_job.build_argv)


class _EmitSink:
    """Progress recorder for ``run``; not a stand-in for the separator."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def emit(self, progress: float, message: str, **extra: Any) -> None:
        self.messages.append(message)


def _set_env(updates: dict[str, str]) -> dict[str, str | None]:
    saved = {key: os.environ.get(key) for key in updates}
    os.environ.update(updates)
    return saved


def _restore_env(saved: dict[str, str | None]) -> None:
    for key, previous in saved.items():
        if previous is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = previous


@pytest.mark.requirement("STEM-5839d")
def test_a_second_overlapping_pending_scope_is_409_and_inserts_nothing(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] a second live scope overlaps [then] 409 and no insert, [else stop]."""
    _arm_jobs_api(library, store, monkeypatch)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))

    first = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert first.status_code == 201, first.text
    assert first.json()["payload"]["stable_ids"] == ["pend1"]

    second = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert first.json()["id"] in detail
    assert "already queued or running" in detail
    assert "scope: pending" in detail

    rows = [row for row in store.list() if row["kind"] == stems_job.JOB_KIND]
    assert len(rows) == 1, "if the overlapping scope still queued a second job then broken"
    assert rows[0]["id"] == first.json()["id"]


@pytest.mark.requirement("STEM-5839d")
def test_a_terminal_stems_job_does_not_block_a_later_pending_scope(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] the overlapping job is cancelled [then] a later scope is 201, [else stop]."""
    _arm_jobs_api(library, store, monkeypatch, with_runner=True)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))

    first = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert first.status_code == 201, first.text
    job_id = first.json()["id"]

    cancelled = library.client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    later = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert later.status_code == 201, later.text
    assert later.json()["payload"]["stable_ids"] == ["pend1"]
    assert later.json()["id"] != job_id


@pytest.mark.requirement("STEM-5839d")
def test_an_active_explicit_id_job_that_does_not_intersect_does_not_409_scope(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] an active job names other songs [then] pending scope is 201, [else stop]."""
    _arm_jobs_api(library, store, monkeypatch)
    fx.seed_track(library.state_db, "ready1", str(fx.audio_file(library.music, "ready1.mp3")))
    fx.write_stem_bundle(library.stems, "ready1")
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))

    explicit = library.client.post(
        "/api/v1/jobs",
        json={
            "kind": stems_job.JOB_KIND,
            "payload": {"stable_ids": ["ready1"], "tier": "LOCAL"},
        },
    )
    assert explicit.status_code == 201, explicit.text
    assert explicit.json()["payload"]["stable_ids"] == ["ready1"]

    pending = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert pending.status_code == 201, pending.text
    assert pending.json()["payload"]["stable_ids"] == ["pend1"]

    overlap = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert overlap.status_code == 409, overlap.text
    assert pending.json()["id"] in overlap.json()["detail"]


@pytest.mark.requirement("STEM-5839d")
def test_a_partial_overlap_refuses_the_whole_scope_and_inserts_nothing(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] a live job owns some snapshot ids [then] 409 and no insert, [else stop]."""
    _arm_jobs_api(library, store, monkeypatch)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))
    fx.seed_track(library.state_db, "pend2", str(fx.audio_file(library.music, "pend2.mp3")))

    explicit = library.client.post(
        "/api/v1/jobs",
        json={
            "kind": stems_job.JOB_KIND,
            "payload": {"stable_ids": ["pend1"], "tier": "LOCAL"},
        },
    )
    assert explicit.status_code == 201, explicit.text

    scope = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert scope.status_code == 409, scope.text
    assert explicit.json()["id"] in scope.json()["detail"]
    assert "already queued or running" in scope.json()["detail"]

    rows = [row for row in store.list() if row["kind"] == stems_job.JOB_KIND]
    assert len(rows) == 1, "if a partial overlap still queued the scope then broken"
    assert rows[0]["id"] == explicit.json()["id"]


@pytest.mark.requirement("STEM-5839d")
def test_explicit_stable_ids_are_not_refused_while_a_scope_job_owns_them(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] explicit ids overlap a live scope [then] the enqueue is 201, [else stop]."""
    _arm_jobs_api(library, store, monkeypatch)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))

    scope = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
    assert scope.status_code == 201, scope.text
    assert scope.json()["payload"]["stable_ids"] == ["pend1"]

    explicit = library.client.post(
        "/api/v1/jobs",
        json={
            "kind": stems_job.JOB_KIND,
            "payload": {"stable_ids": ["pend1"], "tier": "LOCAL"},
        },
    )
    assert explicit.status_code == 201, explicit.text
    assert explicit.json()["payload"]["stable_ids"] == ["pend1"]
    assert explicit.json()["id"] != scope.json()["id"]

    rows = [row for row in store.list() if row["kind"] == stems_job.JOB_KIND]
    assert len(rows) == 2


def _store_write_lock_held(store: JobStore) -> bool:
    """True when some other thread holds the jobs store lock."""
    lock = store._lock
    if lock.acquire(blocking=False):
        lock.release()
        return False
    return True


def _wait_for_held_store_lock(store: JobStore, *, hold_s: float = 0.1) -> None:
    """Wait until an enqueue is blocked inside the store, not merely listing.

    ``list()`` releases the lock at once. A hold this long is the insert
    waiting on another connection's write transaction.
    """
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if _store_write_lock_held(store):
            time.sleep(hold_s)
            if _store_write_lock_held(store):
                return
        else:
            time.sleep(0.01)
    raise AssertionError("scope enqueue never blocked inside the jobs store")


@pytest.mark.requirement("STEM-5839d")
def test_a_scope_enqueue_blocked_on_the_write_lock_cannot_insert_over_a_commit(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] a scope insert races an overlapping commit [then] 409 and one row, [else stop].

    The outsider transaction is what makes the race certain. It holds the
    jobs write lock before the request arrives. A check that already
    committed before the insert is past the point where this row can stop
    it; a check inside the insert transaction sees the row and inserts
    nothing.
    """
    _arm_jobs_api(library, store, monkeypatch)
    fx.seed_track(library.state_db, "pend1", str(fx.audio_file(library.music, "pend1.mp3")))
    outsider = sqlite3.connect(store.db_path, isolation_level=None, timeout=5)
    box: dict[str, Any] = {}

    def _post() -> None:
        try:
            box["response"] = library.client.post("/api/v1/jobs", json=_SCOPE_PENDING)
        except Exception as exc:  # noqa: BLE001 - the assertion below reports the client failure
            box["error"] = exc

    thread = threading.Thread(target=_post)
    outsider.execute("BEGIN IMMEDIATE")
    thread.start()
    try:
        _wait_for_held_store_lock(store)
        outsider.execute(
            "INSERT INTO jobs (id, kind, payload, status, created_at, owner_boot_id) "
            "VALUES (?, 'stems.separate', ?, 'queued', ?, 'outsider')",
            (
                "job-already-there",
                json.dumps({"stable_ids": ["pend1"], "tier": "LOCAL"}, sort_keys=True),
                "2026-10-07T00:00:00.000+00:00",
            ),
        )
        outsider.execute("COMMIT")
    finally:
        if outsider.in_transaction:
            outsider.execute("ROLLBACK")
        thread.join(timeout=30)
        outsider.close()

    assert not thread.is_alive(), "scope enqueue did not finish after the write lock was released"
    assert "error" not in box, box.get("error")
    response = box["response"]
    assert response.status_code == 409, response.text
    assert "job-already-there" in response.json()["detail"]
    assert "already queued or running" in response.json()["detail"]
    rows = [row for row in store.list() if row["kind"] == stems_job.JOB_KIND]
    assert len(rows) == 1, "if the blocked scope enqueue still inserted then broken"
    assert rows[0]["id"] == "job-already-there"


def test_a_measured_ending_commits_while_the_row_is_still_running(store: JobStore) -> None:
    """[if] the row is still running [then] the measured ending is stored, [else stop]."""
    job = store.enqueue("stems.separate", {"stable_ids": ["pend1"]})
    store.claim_queued()

    done = store.finish_while_running(
        job["id"],
        "succeeded",
        progress=1.0,
        message="1 of 1 songs now have stems",
        outcome={"expected": 1, "present": 1, "verdict": "complete"},
    )

    assert done is not None
    assert done["status"] == "succeeded", done
    assert done["progress"] == 1.0
    assert done["message"] == "1 of 1 songs now have stems"
    assert done["outcome"]["verdict"] == "complete"


def test_a_measured_ending_does_not_overwrite_cancel(
    store: JobStore,
) -> None:
    """[if] measurement finishes while cancel has the row [then] cancel still wins, [else stop]."""
    job = store.enqueue("stems.separate", {"stable_ids": ["pend1"]})
    store.claim_queued()
    store.set_progress(job["id"], 0.25, "separating")
    store.begin_cancel(job["id"])

    missed = store.finish_while_running(
        job["id"],
        "succeeded",
        progress=1.0,
        message="1 of 1 songs now have stems",
        outcome={"expected": 1, "present": 1, "verdict": "complete"},
    )
    assert missed is None
    held = store.get(job["id"])
    assert held["status"] == "cancelling", held
    assert held["progress"] == 0.25, held
    assert held["message"] == "separating", held
    assert held["outcome"] is None, held

    cancelled = store.finish(job["id"], "cancelled", error="stopped")
    assert cancelled["status"] == "cancelled", cancelled
    assert cancelled["progress"] == 0.25
    assert cancelled["message"] == "separating"
    assert cancelled["error"] == "stopped"

    late = store.finish_while_running(
        job["id"],
        "failed",
        progress=1.0,
        message="no stems made: 0 of 1 songs have stems",
        error="late measurement",
        outcome={"verdict": "none"},
    )
    assert late is None
    final = store.get(job["id"])
    assert final["status"] == "cancelled", final
    assert final["progress"] == 0.25, final
    assert final["message"] == "separating", final
    assert final["error"] == "stopped", final
    assert final["outcome"] is None, final


def test_cancel_during_outcome_measurement_keeps_the_cancelled_row(
    library: Library, store: JobStore, monkeypatch: pytest.MonkeyPatch, unregister: None
) -> None:
    """[if] cancel lands during outcome measurement [then] the row stays cancelled, [else stop]."""
    _install_env(monkeypatch, library.data_dir, local_stems=True)
    fx.write_stem_bundle(library.stems, "pend1")
    register_worker(stems_job.JOB_KIND, lambda _payload: [sys.executable, "-c", "pass"])
    real_check = stems_outcome_check(lambda _job: (library.stems,))
    started = threading.Event()
    release = threading.Event()
    measured: dict[str, Any] = {}

    def _block_then_measure(job: dict[str, Any], returncode: int, stderr: Sequence[str]) -> Any:
        started.set()
        if not release.wait(timeout=30):
            raise TimeoutError("outcome check was not released")
        outcome = real_check(job, returncode, stderr)
        measured["outcome"] = outcome
        return outcome

    register_outcome_check(stems_job.JOB_KIND, _block_then_measure)

    async def _go() -> tuple[str, dict[str, Any]]:
        runner = JobRunner(store, poll_s=0.05)
        await runner.start()
        try:
            job_id = store.enqueue(stems_job.JOB_KIND, {"stable_ids": ["pend1"], "tier": "LOCAL"})["id"]
            measured = await asyncio.to_thread(started.wait, 30)
            assert measured, "outcome check never started"
            task = runner._tasks[job_id]
            cancelled = await runner.cancel(job_id)
            release.set()
            await asyncio.wait_for(task, 30)
            return job_id, cancelled
        finally:
            release.set()
            await runner.stop()

    job_id, cancelled = asyncio.run(_go())

    assert cancelled["status"] == "cancelled", cancelled
    outcome = measured["outcome"]
    assert outcome.status == "succeeded", outcome
    assert outcome.message == "1 of 1 songs now have stems", outcome
    row = store.get(job_id)
    assert row["status"] == "cancelled", row
    assert row["progress"] == 0.0, row
    assert row["message"] is None, row
    assert row["outcome"] is None, row
    assert row["message"] != "1 of 1 songs now have stems"
    detail = _job_detail(store, job_id)
    assert detail["status"] == "cancelled", detail
    assert detail["message"] is None, detail
    assert detail["outcome"] is None, detail


@pytest.mark.requirement("STEM-5839d")
def test_modal_run_skips_a_track_the_reader_accepts(tmp_path: Path) -> None:
    """[if] a frozen id already validates as a bundle [then] it is not separated, [else stop]."""
    from scripts.stems_modal_worker import TrackJob, run

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    saved = _set_env({"MDT_LIBRARY_MODE": "local"})
    try:
        root = stems_job.stems_root(data_dir)
        assert root.is_relative_to(data_dir), root
        fx.write_stem_bundle(root, "ready1")
        audio = tmp_path / "ready1.mp3"
        audio.write_bytes(b"x" * 4096)
        sink = _EmitSink()
        code = run(
            [TrackJob("ready1", audio, 1_000, audio.stat().st_size)],
            "LOCAL",
            data_dir,
            sink,
            transport="neither-relay-nor-direct",
        )
    finally:
        _restore_env(saved)

    assert code == 0
    assert any("up to date" in message for message in sink.messages), sink.messages


@pytest.mark.requirement("STEM-5839d")
def test_modal_run_does_not_skip_a_manifest_with_a_missing_stem(tmp_path: Path) -> None:
    """[if] a manifest names a missing stem [then] the separator is entered, [else stop]."""
    from scripts.stems_modal_worker import TrackJob, run

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    saved = _set_env({"MDT_LIBRARY_MODE": "local"})
    try:
        root = stems_job.stems_root(data_dir)
        _corrupt_bundle(root, "cut1")
        audio = tmp_path / "cut1.mp3"
        audio.write_bytes(b"x" * 4096)
        sink = _EmitSink()
        with pytest.raises(SystemExit, match="unknown --transport") as caught:
            run(
                [TrackJob("cut1", audio, 1_000, audio.stat().st_size)],
                "LOCAL",
                data_dir,
                sink,
                transport="neither-relay-nor-direct",
            )
    finally:
        _restore_env(saved)

    assert caught.value.code != 0
    assert not any("up to date" in message for message in sink.messages), sink.messages


@pytest.mark.requirement("STEM-5839d")
def test_modal_run_skips_a_bundle_only_in_the_cards_second_root(tmp_path: Path) -> None:
    """[if] the card's second root holds the only valid bundle [then] it is skipped, [else stop]."""
    from scripts.stems_modal_worker import TrackJob, run

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    saved = _set_env({"MDT_LIBRARY_MODE": "local"})
    try:
        roots = stems_job.stems_measure_roots(data_dir)
        write_root = stems_job.stems_root(data_dir)
        assert roots[0] == write_root, roots
        assert len(roots) == 2, roots
        fx.write_stem_bundle(roots[1], "ready1")
        assert not (write_root / "ready1").exists()
        audio = tmp_path / "ready1.mp3"
        audio.write_bytes(b"x" * 4096)
        sink = _EmitSink()
        code = run(
            [TrackJob("ready1", audio, 1_000, audio.stat().st_size)],
            "LOCAL",
            data_dir,
            sink,
            transport="neither-relay-nor-direct",
        )
    finally:
        _restore_env(saved)

    assert code == 0
    assert any("up to date" in message for message in sink.messages), sink.messages


@pytest.mark.requirement("STEM-5839d")
def test_modal_run_enters_the_separator_when_the_manifest_is_missing(tmp_path: Path) -> None:
    """[if] a frozen id has no bundle [then] the separator is entered, [else stop]."""
    from scripts.stems_modal_worker import TrackJob, run

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    saved = _set_env({"MDT_LIBRARY_MODE": "local"})
    try:
        root = stems_job.stems_root(data_dir)
        assert root.is_relative_to(data_dir), root
        audio = tmp_path / "pend1.mp3"
        audio.write_bytes(b"x" * 4096)
        sink = _EmitSink()
        with pytest.raises(SystemExit, match="unknown --transport") as caught:
            run(
                [TrackJob("pend1", audio, 1_000, audio.stat().st_size)],
                "LOCAL",
                data_dir,
                sink,
                transport="neither-relay-nor-direct",
            )
    finally:
        _restore_env(saved)

    assert caught.value.code != 0


@pytest.mark.requirement("STEM-5839d")
def test_modal_run_does_not_send_a_bundled_id_beside_a_missing_one(tmp_path: Path) -> None:
    """[if] one frozen id is already bundled [then] only the other is sent, [else stop]."""
    import wave

    from scripts.stems_modal_worker import TrackJob, run

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    audio = tmp_path / "clip.wav"
    with wave.open(str(audio), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(44_100)
        # Two seconds, the separator double's own clip length. A 0.1 s source
        # made four 320 kbps MP3 parts 1.43x the source once LAME's frame
        # padding was counted, and the whole-set size gate refused the set.
        handle.writeframes(b"\x00\x00" * 176_400)
    saved = _set_env(
        {
            "MDT_LIBRARY_MODE": "local",
            "MDT_STEMS_SEPARATOR": "tests.stems.modal_separator_double:separate",
        }
    )
    try:
        root = stems_job.stems_root(data_dir)
        assert root.is_relative_to(data_dir), root
        manifest = fx.write_stem_bundle(root, "ready1") / "manifest.json"
        before = manifest.read_bytes()
        sink = _EmitSink()
        code = run(
            [
                TrackJob("ready1", audio, 200, audio.stat().st_size),
                TrackJob("pend1", audio, 200, audio.stat().st_size),
            ],
            "M",
            data_dir,
            sink,
        )
        pend_manifest = (root / "pend1" / "manifest.json").read_text(encoding="utf-8")
    finally:
        _restore_env(saved)

    assert code == 0, sink.messages
    assert manifest.read_bytes() == before, "if the bundled id was sent to the separator then broken"
    assert "test-double" in pend_manifest
    assert "pend1" in pend_manifest
