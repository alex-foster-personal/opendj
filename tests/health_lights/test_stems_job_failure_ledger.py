"""ENRICH-04: a failed user-started stems job reaches ``failed.stems``.

The production path, end to end: the engine's own kind wiring
(``apps.engine_core.app._register_job_kinds``), the real JobStore and
JobRunner, a real forked worker, the real finish observer, the real outcome
ledger, the real ``GET /ingest/coverage`` reading and the real ``stems_ask``.
Most tests substitute ONE thing, the worker's argv, so the run fails (or
succeeds, or sleeps) on cue instead of renting a GPU. The scope tests run the
REAL stems worker (``stems_job.build_argv``) with only its vendor call swapped
for a separator that fails every track (``stems_failing_separator``), so the
worker's own selection and its own failure report are what get attributed.

Single-line intent:
  - if a failed stems job is not written to the ledger then the enrich card
    reads "nothing failed" about a separation the user asked for and lost
  - if a track whose bundle landed is recorded then the card overstates failure
  - if a success or a cancel records anything then the card reports failures
    that did not happen
  - if a failed scope job (the card's own button) records nothing then the
    card still reads "pending" about a separation that failed
  - if it records a track the worker never selected (pending only by the time
    the run ended, whatever its created_at says) then the card reports a
    failure for a separation nobody attempted
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.engine_core import app as engine_app
from apps.engine_core.config import EngineConfig
from apps.engine_core.jobs import api as jobs_api
from apps.engine_core.jobs.runner import JobRunner, register_worker, unregister_worker
from apps.engine_core.jobs.store import JobStore
from apps.stems import job as stems_job
from apps.webui.server import coverage_outcomes, coverage_stems_jobs, enrich_prompt
from apps.webui.server.stems_scope import pending_stems_scope
from tests.health_lights import fixtures as fx
from tests.health_lights import stems_failing_separator
from tests.health_lights.conftest import Library

TERMINAL = {"succeeded", "failed", "cancelled", "unknown"}
SCRIPTS = {
    "fail": "import sys; sys.stderr.write('separator crashed\\n'); sys.exit(3)",
    "succeed": "pass",
    "sleep": "import time; time.sleep(600)",
}


@pytest.fixture
def engine_kinds() -> Iterator[None]:
    """The engine's real registrations, with only the worker argv swapped."""
    engine_app._register_job_kinds()
    yield
    unregister_worker(stems_job.JOB_KIND)


def _use_worker(script: str) -> None:
    register_worker(stems_job.JOB_KIND, lambda _p: [sys.executable, "-c", SCRIPTS[script]])


def _store(tmp_path: Path) -> JobStore:
    store = JobStore(tmp_path / "jobs.db", boot_id="boot-a", owner_pid=os.getpid())
    store.recover()
    return store


async def _until(store: JobStore, job_id: str, wanted: set[str]) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + 20
    while True:
        row = store.get(job_id)
        if row["status"] in wanted and (row["status"] != "running" or row["worker_pgid"]):
            return row
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"job never reached {wanted}: {row}")
        await asyncio.sleep(0.02)


def _run_job(store: JobStore, payload: dict[str, Any], *, cancel: bool = False) -> dict[str, Any]:
    async def drive() -> dict[str, Any]:
        runner = JobRunner(store, poll_s=0.01)
        await runner.start()
        job = store.enqueue(stems_job.JOB_KIND, payload)
        if cancel:
            await _until(store, job["id"], {"running"})
            await runner.cancel(job["id"])
        await _until(store, job["id"], TERMINAL)
        # stop() gathers the run task, so the finish observer has run by now.
        await runner.stop()
        return store.get(job["id"])

    return asyncio.run(drive())


def _seed(library: Library, *stable_ids: str) -> None:
    for stable_id in stable_ids:
        audio = fx.audio_file(library.music, f"{stable_id}.mp3")
        fx.seed_track(library.state_db, stable_id, str(audio))


def _ledger(library: Library) -> dict[tuple[str, str], coverage_outcomes.Outcome]:
    return coverage_outcomes.OutcomeStore(coverage_outcomes.store_path(library.data_dir)).load()


def _coverage(library: Library) -> dict[str, Any]:
    response = library.client.get("/api/v1/ingest/coverage")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.requirement("ENRICH-04")
def test_a_failed_stems_job_reaches_failed_stems_for_the_track_with_no_bundle(
    library: Library, engine_kinds: None, tmp_path: Path
) -> None:
    """[if] a stems job fails with a target still unbundled [then] that target reaches failed.stems, [else stop]."""
    _seed(library, "lost", "landed")
    fx.write_stem_bundle(library.stems, "landed")
    _use_worker("fail")
    store = _store(tmp_path)

    final = _run_job(store, {"stable_ids": ["lost", "landed"], "data_dir": str(library.data_dir)})
    store.close()

    assert final["status"] == "failed", final
    ledger = _ledger(library)
    assert set(ledger) == {("stems", "lost")}, ledger
    outcome = ledger[("stems", "lost")]
    assert outcome.kind == "failed"
    assert outcome.attempts == coverage_outcomes.MAX_ATTEMPTS
    assert final["id"] in outcome.reason and "worker exited 3" in outcome.reason
    coverage = _coverage(library)
    assert coverage["failed"]["stems"] == 1, coverage["failed"]
    assert coverage["done"]["stems"] == 1
    assert coverage["pending"]["stems"] == 0
    ask = enrich_prompt.stems_ask(coverage, {})
    assert ask["state"] == "failed", ask
    assert ask["failed"] == 1


@pytest.mark.requirement("ENRICH-04")
def test_control_a_succeeded_stems_job_records_nothing(library: Library, engine_kinds: None, tmp_path: Path) -> None:
    """[if] a stems job succeeds [then] the ledger stays empty, [else stop]."""
    _seed(library, "a")
    _use_worker("succeed")
    store = _store(tmp_path)
    final = _run_job(store, {"stable_ids": ["a"], "data_dir": str(library.data_dir)})
    store.close()
    assert final["status"] == "succeeded", final
    assert _ledger(library) == {}
    assert _coverage(library)["failed"]["stems"] == 0


@pytest.mark.requirement("ENRICH-04")
def test_control_a_cancelled_stems_job_records_nothing(library: Library, engine_kinds: None, tmp_path: Path) -> None:
    """[if] a stems job is cancelled [then] the ledger stays empty, [else stop]."""
    _seed(library, "a")
    _use_worker("sleep")
    store = _store(tmp_path)
    final = _run_job(store, {"stable_ids": ["a"], "data_dir": str(library.data_dir)}, cancel=True)
    store.close()
    assert final["status"] == "cancelled", final
    assert _ledger(library) == {}
    assert _coverage(library)["failed"]["stems"] == 0


@pytest.fixture
def real_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real stems worker, with its vendor call failing every track.

    Pinned to the Modal worker because it is the one that reads
    ``MDT_STEMS_SEPARATOR``; with no relay configured ``build_argv`` would
    otherwise pick the local htdemucs worker.
    """
    monkeypatch.setattr("apps.stems.routing.resolve_stems_executor", lambda **_: "modal")
    monkeypatch.setenv("MDT_STEMS_SEPARATOR", "tests.health_lights.stems_failing_separator:separate")


@pytest.mark.requirement("ENRICH-04")
def test_a_failed_scope_job_reaches_failed_stems_for_the_tracks_its_worker_failed(
    library: Library, engine_kinds: None, real_worker: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a scope job's worker fails tracks [then] exactly those fail, [else stop].

    The enrich card's button sends ``scope: pending``. STEM-58 resolves that
    to stable_ids at enqueue, and the worker is not allowed to re-scope.
    "late" joins the library DURING the run with an old created_at (a
    CloudSync-preserved stamp), so it is pending when the run ends; the
    stored target list, fixed before the run, is what gets attributed.
    """
    _seed(library, "lost", "landed")
    fx.write_stem_bundle(library.stems, "landed")
    fx.seed_track(library.state_db, "gone", str(library.music / "gone.mp3"))
    monkeypatch.setenv(
        stems_failing_separator.LATE_ENV, f"late|{library.state_db}|{library.music / 'late.mp3'}"
    )
    store = _store(tmp_path)
    app = library.app
    app.include_router(jobs_api.router, prefix="/api/v1")
    app.state.engine_cfg = EngineConfig(data_dir=library.data_dir)
    app.state.jobs_store = store
    app.state.stems_scope_fn = lambda: pending_stems_scope(app)
    enqueued = library.client.post(
        "/api/v1/jobs",
        json={
            "kind": stems_job.JOB_KIND,
            "payload": {
                "scope": stems_job.SCOPE_PENDING,
                "data_dir": str(library.data_dir),
            },
        },
    )
    assert enqueued.status_code == 201, enqueued.text
    payload = enqueued.json()["payload"]
    assert payload["stable_ids"] == ["lost"], payload
    assert "scope" not in payload

    async def drive() -> dict[str, Any]:
        runner = JobRunner(store, poll_s=0.01)
        await runner.start()
        await _until(store, enqueued.json()["id"], TERMINAL)
        await runner.stop()
        return store.get(enqueued.json()["id"])

    final = asyncio.run(drive())
    store.close()
    assert final["status"] == "failed", final
    assert "lost: " + stems_failing_separator.ERROR in final["error"], final["error"]
    # Positive control on the double: "late" really did join, with audio,
    # and really is pending now, so leaving it out is attribution, not luck.
    coverage = _coverage(library)
    assert coverage["pending"]["stems"] == 1, coverage["pending"]
    # "landed" has its bundle, "gone" has no audio, and the worker never
    # selected "late": only "lost" was attempted and failed.
    assert set(_ledger(library)) == {("stems", "lost")}
    assert coverage["failed"]["stems"] == 1, coverage["failed"]
    ask = enrich_prompt.stems_ask(coverage, {})
    assert ask["failed"] == 1, ask


@pytest.mark.requirement("ENRICH-04")
def test_a_scope_job_that_names_no_track_records_nothing(
    library: Library, engine_kinds: None, tmp_path: Path
) -> None:
    """[if] a scope job dies before reporting any track [then] no track is blamed, [else stop].

    The failed job row stays the run's only record: nothing knows which
    pending tracks it would have reached.
    """
    _seed(library, "a", "b")
    _use_worker("fail")
    store = _store(tmp_path)
    final = _run_job(store, {"scope": stems_job.SCOPE_PENDING, "data_dir": str(library.data_dir)})
    store.close()
    assert final["status"] == "failed", final
    assert _ledger(library) == {}
    assert _coverage(library)["pending"]["stems"] == 2


def test_reported_failures_reads_only_library_ids_from_the_failure_report() -> None:
    """Only ``<library id>: <error>`` lines of the stderr tail count, once each, in order."""
    blob = (
        "worker exited 3. stdout tail: b: not this one. stderr tail: "
        "[stems-worker] scope=pending: 3 pending, 0 already done | "
        "[stems-worker] failures: | "
        "  b: CUDA out of memory | "
        "  a: relay said: 503 | "
        "  error: not a track | "
        "  session budget 600s exceeded at track c | "
        "  a: listed twice"
    )
    job = {"error": blob}
    assert coverage_stems_jobs.reported_failures(job, {"a", "b", "c"}) == ["b", "a"]
    # Negative controls: no stderr tail, no error at all.
    assert coverage_stems_jobs.reported_failures({"error": "worker exited 3"}, {"a"}) == []
    assert coverage_stems_jobs.reported_failures({"error": None}, {"a"}) == []


@pytest.mark.requirement("ENRICH-04")
def test_control_a_cancelled_scope_job_records_nothing(library: Library, engine_kinds: None, tmp_path: Path) -> None:
    """[if] a scope job is cancelled [then] the ledger stays empty, [else stop]."""
    _seed(library, "a")
    _use_worker("sleep")
    store = _store(tmp_path)
    final = _run_job(store, {"scope": stems_job.SCOPE_PENDING, "data_dir": str(library.data_dir)}, cancel=True)
    store.close()
    assert final["status"] == "cancelled", final
    assert _ledger(library) == {}


def test_unbundled_targets_keeps_the_payload_data_dir_in_remote_library_mode(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] remote mode stores bundles under the crate [then] the ledger still keys the payload dir, [else stop]."""
    crate = tmp_path / "crate"
    monkeypatch.setenv("MDT_LIBRARY_MODE", "remote")
    monkeypatch.setenv("MDT_CRATE_ROOT", str(crate))
    _seed(library, "lost")
    job = {
        "payload": {"stable_ids": ["lost"], "data_dir": str(library.data_dir)},
        "status": "failed",
    }
    targets = coverage_stems_jobs.unbundled_targets(job)
    assert targets is not None
    data_dir, stable_ids = targets
    assert data_dir == library.data_dir
    assert stable_ids == ["lost"]


def test_unbundled_targets_counts_a_corrupt_bundle_as_missing(library: Library) -> None:
    """[if] only the manifest survived [then] the track still has no bundle, [else stop]."""
    _seed(library, "cut", "ok")
    fx.write_stem_bundle(library.stems, "ok")
    bundle = fx.write_stem_bundle(library.stems, "cut")
    (bundle / "instrumental.mp3").unlink()
    job = {
        "payload": {"stable_ids": ["cut", "ok"], "data_dir": str(library.data_dir)},
        "status": "failed",
    }
    targets = coverage_stems_jobs.unbundled_targets(job)
    assert targets is not None
    _data_dir, stable_ids = targets
    assert stable_ids == ["cut"]
