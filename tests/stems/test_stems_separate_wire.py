"""STEM-77: the deck's "Separate this track" payload, through the REAL routes.

The frontend store (``apps/webui/frontend/src/lib/rb/stem-separate.svelte.ts``)
is unit tested under node with ``globalThis.fetch`` standing in for the
network, because the browser-to-engine edge is a real process boundary. A
double there is only honest if something proves it speaks the server's
language. This module is that proof, from the server side:

- ``WIRE`` (``apps/webui/frontend/tests/unit/fixtures/stems-separate-wire.json``)
  holds the request the store sends and the responses these routes gave it,
  captured from this app. The node test asserts the store sends exactly
  ``WIRE[...]["request"]`` and answers it with ``WIRE[...]["response"]``.
- These tests send that same request to the real ``POST /api/v1/jobs`` (the
  engine's own jobs router, real ``JobStore``, kinds registered by the
  engine's real composition root) and the real ``GET /api/v1/stems/plan``,
  and require the live answers to equal the captured ones, apart from the
  fields that differ per run (id, created_at, owner pid and boot id). So a
  drift on either side, in the payload the store sends or in how the server
  canonicalizes it, fails a real test here or there.
- The stored row's payload is then turned into the worker argv by the same
  ``worker_argv`` the runner execs at claim time (``runner.py``), which is
  the boundary short of spawning a real GPU worker; the spawn onward is
  ``tests/stems/test_stems_job_pipeline.py``.

Single-line intent:
  - if the store's per-track payload stops being one the route accepts then
    the deck button enqueues nothing, and only a browser would notice
  - if canonical_payload stops keeping stable_ids then the store cannot find
    its own job (it matches rows on payload.stable_ids)
  - if a scope job stops naming the card's pending songs (STEM-58) then its
    outcome check cannot measure them and a deck cannot see its track in it
  - if 'pending' stops covering a track with audio on disk and no bundle then
    treating a scope job as covering a NO STEMS deck is wrong

The environment is the shipped build's (relay transport, configured), set as
environment, the way a build is configured; no production code is patched.
The engine's library is a private tmp dir: ``MDT_DATA_DIR`` and the coverage
globals ingest derives from it at import point there (``engine_library``).

-Claude
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.jobs.api import JobReenqueueConflictOut, StemsJobActiveOut
from apps.engine_core.jobs.runner import worker_argv
from apps.engine_core.jobs.stems_dedup import covering_job
from apps.engine_core.jobs.store import JobStore
from apps.stems.job import JOB_KIND
from apps.stems.selection import library_buckets
from tests.stems.stems_separate_wire_helpers import (
    READY_ID,
    TRACK_ID,
    WIRE,
    _ended,
    _normalized,
    _post_from_own_engine,
    _scope_moved_to,
)
from tests.stems.stems_separate_wire_helpers import (
    shipped_build_env as _shipped_build_env_fixture,  # noqa: F401 -- pytest fixture
)


def test_the_store_payload_is_accepted_and_canonicalized_as_captured(client: TestClient, data_dir: Path) -> None:
    sent = WIRE["enqueue_track"]["request"]
    assert sent == {"kind": JOB_KIND, "payload": {"stable_ids": [TRACK_ID], "tier": "M"}}

    response = client.post("/api/v1/jobs", json=sent)

    assert response.status_code == 201, response.text
    row = response.json()
    assert _normalized(row) == _normalized(WIRE["enqueue_track"]["response"])
    # What the frontend reads off the row, spelled out rather than only diffed.
    assert row["kind"] == JOB_KIND
    assert row["status"] == "queued"
    assert row["payload"]["stable_ids"] == [TRACK_ID]
    assert row["payload"]["data_dir"] == str(data_dir), "the engine stamps its own library (#13583)"
    assert "scope" not in row["payload"]
    assert client.get(f"/api/v1/jobs/{row['id']}").json() == row


def test_the_stored_row_builds_the_argv_the_runner_would_exec(client: TestClient) -> None:
    row = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"]).json()
    stored = client.get(f"/api/v1/jobs/{row['id']}").json()

    argv = worker_argv(stored["kind"], stored["payload"])

    assert argv[argv.index("--stable-id") + 1] == TRACK_ID
    assert argv[argv.index("--tier") + 1] == "M"
    assert "--scope" not in argv


def test_a_scope_job_names_the_cards_pending_songs_and_records_its_scope(client: TestClient, data_dir: Path) -> None:
    """[if] a scope job is stored as ``scope: pending`` for its worker to resolve [then] fail, [else stop].

    STEM-58 (#5839) resolves the scope at enqueue to the enrich card's "not
    yet" songs, so the row names them and its outcome check measures each;
    the scope it came from is kept under ``resolved_from``.
    """
    response = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])

    assert response.status_code == 201, response.text
    row = response.json()
    assert _normalized(row) == _normalized(WIRE["enqueue_scope"]["response"])
    assert "scope" not in row["payload"]
    assert row["payload"]["stable_ids"] == [TRACK_ID]
    assert row["payload"]["resolved_from"]["scope"] == "pending"
    assert row["payload"]["data_dir"] == str(data_dir)
    argv = worker_argv(row["kind"], row["payload"])
    assert argv[argv.index("--stable-id") + 1] == TRACK_ID
    assert "--scope" not in argv


def test_scope_pending_covers_a_no_stems_track_with_audio_and_not_a_ready_one(
    data_dir: Path,
) -> None:
    """The fact the frontend relies on when it counts an active scope job as
    covering a NO STEMS deck. The ready track is the negative control: the
    reader must be able to say a track is NOT pending."""
    buckets = library_buckets(data_dir)

    assert buckets.pending_ids() == [TRACK_ID]
    assert buckets.ready == [READY_ID]


def test_the_plan_answers_as_captured(client: TestClient) -> None:
    response = client.get("/api/v1/stems/plan", params={"tier": "M"})

    assert response.status_code == 200, response.text
    plan = response.json()
    captured = WIRE["plan"]["response"]
    estimates = ("estimate_seconds", "estimate_usd")
    # Estimates come from measured throughput, which is re-measured over time.
    for key in estimates:
        assert isinstance(plan[key], (int, float)) and plan[key] >= 0
    assert {k: v for k, v in plan.items() if k not in estimates} == {
        k: v for k, v in captured.items() if k not in estimates
    }
    assert plan["transport_refusal"] is None and plan["local_refusal"] is None


# ----- dedup at the store boundary (Codex P1 on e29c3d727) --------------------
#
# The client's "is a job already active?" check and its POST are a
# check-then-act: two tabs or agents can both pass it before either answer
# lands. The refusal therefore lives in the store's insert transaction.


def test_concurrent_enqueues_from_separate_processes_make_one_row(
    shipped_build_env: None, data_dir: Path, tmp_path: Path
) -> None:
    import multiprocessing

    ctx = multiprocessing.get_context("spawn")
    go, out = ctx.Event(), ctx.Queue()
    jobs_db = tmp_path / "shared-jobs.db"
    JobStore(jobs_db, boot_id="boot-init", owner_pid=os.getpid()).close()
    request = WIRE["enqueue_track"]["request"]
    workers = [
        ctx.Process(
            target=_post_from_own_engine,
            args=(str(jobs_db), str(data_dir), request, go, out),
        )
        for _ in range(4)
    ]
    for worker in workers:
        worker.start()
    go.set()
    answers = [out.get(timeout=120) for _ in workers]
    for worker in workers:
        worker.join(60)
        assert worker.exitcode == 0

    created = [body for code, body in answers if code == 201]
    refused = [body for code, body in answers if code == 409]
    assert len(created) == 1, answers
    assert len(refused) == 3, answers
    for body in refused:
        assert body["detail"]["code"] == "stems_job_active"
        assert body["detail"]["job"]["id"] == created[0]["id"]
    reader = JobStore(jobs_db, boot_id="boot-read", owner_pid=os.getpid())
    try:
        rows = [row for row in reader.list() if row["kind"] == JOB_KIND]
    finally:
        reader.close()
    assert [row["id"] for row in rows] == [created[0]["id"]]


def test_concurrent_enqueues_on_two_connections_make_one_row_per_track(
    tmp_path: Path,
) -> None:
    """Twenty races on two connections to one file, released by a barrier:
    the store's own transaction, not the HTTP layer, is what serializes them."""
    import threading

    jobs_db = tmp_path / "raced.db"
    stores = [JobStore(jobs_db, boot_id=f"boot-{n}", owner_pid=os.getpid()) for n in (1, 2)]
    try:
        for round_no in range(20):
            payload = {"executor": "modal", "stable_ids": [f"race-{round_no}"], "tier": "M"}
            barrier = threading.Barrier(2)
            results: list[bool] = []

            def _enqueue(
                store: JobStore,
                barrier: threading.Barrier = barrier,
                payload: dict[str, Any] = payload,
                results: list[bool] = results,
            ) -> None:
                barrier.wait()
                _row, created = store.enqueue_unless_active(
                    JOB_KIND,
                    payload,
                    conflicts=lambda active: covering_job(active, payload, default_data_dir=tmp_path),
                )
                results.append(created)

            threads = [threading.Thread(target=_enqueue, args=(store,)) for store in stores]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
            assert sorted(results) == [False, True], round_no
        rows = stores[0].list(limit=1000)
        assert len(rows) == 20
        assert len({row["payload"]["stable_ids"][0] for row in rows}) == 20
    finally:
        for store in stores:
            store.close()


def test_a_duplicate_gets_409_carrying_the_active_job_as_captured(client: TestClient) -> None:
    first = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"]).json()

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_duplicate"]["request"])

    assert response.status_code == WIRE["enqueue_duplicate"]["status"] == 409
    detail = response.json()["detail"]
    captured = WIRE["enqueue_duplicate"]["response"]["detail"]
    assert detail["code"] == captured["code"] == "stems_job_active"
    assert detail["job"] == client.get(f"/api/v1/jobs/{first['id']}").json()
    assert _normalized(detail["job"]) == _normalized(captured["job"])
    assert [row["id"] for row in client.get("/api/v1/jobs").json()] == [first["id"]]


def test_the_409_bodies_match_the_declared_contract(client: TestClient) -> None:
    """[if] the 409 shape is not declared, or the real body drifts from it [then] a generated client lies, so fail."""
    paths = client.get("/openapi.json").json()["paths"]
    for path, model in (
        ("/api/v1/jobs", "StemsJobActiveOut"),
        ("/api/v1/jobs/{job_id}/reenqueue", "JobReenqueueConflictOut"),
    ):
        declared = paths[path]["post"]["responses"]["409"]["content"]["application/json"]["schema"]
        assert declared == {"$ref": f"#/components/schemas/{model}"}, path

    ended = _ended(client, WIRE["enqueue_track"]["request"])
    client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])
    duplicate = client.post("/api/v1/jobs", json=WIRE["enqueue_duplicate"]["request"])
    reenqueued = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")
    assert (duplicate.status_code, reenqueued.status_code) == (409, 409)
    StemsJobActiveOut.model_validate(duplicate.json(), strict=True)
    JobReenqueueConflictOut.model_validate(reenqueued.json(), strict=True)
    StemsJobActiveOut.model_validate({"detail": WIRE["enqueue_duplicate"]["response"]["detail"]}, strict=True)


def test_a_queued_scope_job_does_not_refuse_a_track_request(client: TestClient) -> None:
    """[if] a scope job is queued [then] an explicit request for a pending track still goes in, [else stop].

    The scope worker takes the pending ids only when it starts, and the
    track can lose its audio before then, which that run would skip while an
    explicit run still hydrates it from R2; the row records no ids, so
    nothing can hold the track in it (Codex on #6819).

    MUTATION TARGET: let a queued scope row cover a per-track request.
    """
    scope = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"]).json()

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])

    assert response.status_code == 201, response.text
    assert response.json()["id"] != scope["id"]
    assert response.json()["payload"]["stable_ids"] == [TRACK_ID]


def test_a_second_scope_request_beside_a_queued_one_is_refused_naming_it(client: TestClient) -> None:
    """[if] a scope job is queued [then] a second scope request is a 409 naming it and queues nothing, [else stop].

    Since STEM-58/61 (#5839) the first job owns the songs the second would
    resolve to, so the store refuses the overlap before the duplicate rule
    runs, with a sentence naming the owner (``_active_stems_overlap_detail``),
    not the structured ``stems_job_active`` body the library prompt adopts.
    """
    first = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"]).json()

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and f"(job {first['id']})" in detail, detail
    assert [row["id"] for row in client.get("/api/v1/jobs").json()] == [first["id"]]


def test_control_a_different_track_still_enqueues(client: TestClient) -> None:
    client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])
    other = {"kind": JOB_KIND, "payload": {"stable_ids": [READY_ID], "tier": "M"}}

    response = client.post("/api/v1/jobs", json=other)

    assert response.status_code == 201, response.text
    assert len(client.get("/api/v1/jobs").json()) == 2


@pytest.mark.parametrize("terminal", ["succeeded", "failed", "cancelled", "unknown"])
def test_control_a_finished_job_does_not_block(client: TestClient, terminal: str) -> None:
    first = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"]).json()
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    if terminal == "cancelled":
        store.cancel_queued(first["id"])
    else:
        store.claim_queued()
        store.finish(first["id"], terminal, error=None if terminal == "succeeded" else "boom")
    assert store.get(first["id"])["status"] == terminal

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])

    assert response.status_code == 201, response.text
    assert response.json()["id"] != first["id"]


def test_control_other_kinds_are_not_deduplicated(client: TestClient) -> None:
    from apps.engine_core.jobs.runner import register_worker, unregister_worker

    register_worker("test-wire-echo", lambda p: ["true", str(p)])
    try:
        request = {"kind": "test-wire-echo", "payload": {"stable_ids": [TRACK_ID]}}
        codes = [client.post("/api/v1/jobs", json=request).status_code for _ in range(2)]
    finally:
        unregister_worker("test-wire-echo")
    assert codes == [201, 201]


# ----- the same rule on re-enqueue -------------------------------------------


def test_reenqueue_beside_an_active_job_for_the_track_is_409_and_changes_nothing(
    client: TestClient,
) -> None:
    ended = _ended(client, WIRE["enqueue_track"]["request"])
    active = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"]).json()
    assert active["status"] == "queued"

    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "stems_job_active"
    assert detail["job"] == client.get(f"/api/v1/jobs/{active['id']}").json()
    assert client.get(f"/api/v1/jobs/{ended['id']}").json() == ended, "the row stays as it was"


def test_reenqueue_beside_a_queued_scope_job_goes_in(client: TestClient) -> None:
    """A per-track re-run is the same explicit request (Codex on #6819).
    Control: re-enqueueing an ended scope run beside a queued one is still
    its duplicate."""
    ended = _ended(client, WIRE["enqueue_track"]["request"])
    ended_scope = _ended(client, WIRE["enqueue_scope"]["request"])
    scope = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"]).json()

    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"

    duplicate = client.post(f"/api/v1/jobs/{ended_scope['id']}/reenqueue")
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json()["detail"]["job"]["id"] == scope["id"]
    assert client.get(f"/api/v1/jobs/{ended_scope['id']}").json() == ended_scope


# ----- a started scope job does not cover an explicit request (Codex P2 4284606862)
#
# A scope job's row names the songs it resolved at enqueue (STEM-58), but an
# explicit per-track request is never folded into a scope snapshot
# (``stems_dedup._superset_job``), queued or started. A new SCOPE request is
# refused while any active job owns its songs (STEM-61).


@pytest.mark.parametrize("status", ["running", "cancelling"])
def test_a_started_scope_job_does_not_refuse_a_track_request(client: TestClient, status: str) -> None:
    _scope_moved_to(client, status)

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])

    assert response.status_code == 201, response.text
    assert response.json()["payload"]["stable_ids"] == [TRACK_ID]


@pytest.mark.parametrize("status", ["running", "cancelling"])
def test_a_started_scope_job_does_not_refuse_a_re_enqueue(client: TestClient, status: str) -> None:
    ended = _ended(client, WIRE["enqueue_track"]["request"])
    _scope_moved_to(client, status)

    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"


def test_control_a_started_scope_job_still_refuses_a_scope_request_for_its_songs(
    client: TestClient,
) -> None:
    """Overshoot: ignoring scope rows altogether would pass the two tests above.

    The started job owns the songs a new scope request resolves to, so the
    request is refused naming it and nothing is queued (STEM-61).
    """
    started = _scope_moved_to(client, "running")

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])

    assert response.status_code == 409, response.text
    assert f"(job {started['id']})" in response.json()["detail"]
    assert [row["id"] for row in client.get("/api/v1/jobs").json()] == [started["id"]]


def test_control_a_running_per_track_job_still_refuses(client: TestClient) -> None:
    """Overshoot: a running row whose ids are KNOWN still covers them."""
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    first = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"]).json()
    store.claim_queued()
    assert store.get(first["id"])["status"] == "running"

    response = client.post("/api/v1/jobs", json=WIRE["enqueue_track"]["request"])

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["job"]["id"] == first["id"]


def test_the_worker_resolves_scope_pending_once_at_startup() -> None:
    """The fact the rule rests on, read from the worker itself: main() calls
    _resolve_pending_ids exactly once, before any work, and nothing else
    re-reads the pending set. If the worker learns to re-poll, this fails and
    the rule above can be relaxed."""
    import ast

    source = (Path(__file__).resolve().parents[2] / "scripts" / "stems_r2_first_worker.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_resolve_pending_ids"
    ]
    assert len(calls) == 1, f"expected one snapshot of the pending ids, found {len(calls)}"
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    assert any(call in list(ast.walk(main)) for call in calls), "the snapshot is taken in main()"


def test_control_reenqueue_with_no_conflict_still_requeues(client: TestClient) -> None:
    ended = _ended(client, WIRE["enqueue_track"]["request"])
    other = {"kind": JOB_KIND, "payload": {"stable_ids": [READY_ID], "tier": "M"}}
    assert client.post("/api/v1/jobs", json=other).status_code == 201

    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"
    assert response.json()["attempt"] == ended["attempt"] + 1


def test_control_reenqueue_of_other_kinds_is_not_deduplicated(client: TestClient) -> None:
    from apps.engine_core.jobs.runner import register_worker, unregister_worker

    register_worker("test-wire-echo", lambda p: ["true", str(p)])
    try:
        request = {"kind": "test-wire-echo", "payload": {"stable_ids": [TRACK_ID]}}
        ended = _ended(client, request)
        assert client.post("/api/v1/jobs", json=request).status_code == 201
        response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")
    finally:
        unregister_worker("test-wire-echo")
    assert response.status_code == 200, response.text


def test_the_unknown_resolution_path_checks_too_and_leaves_the_row(tmp_path: Path) -> None:
    """resolve_and_requeue is the other way a row goes back to queued."""
    from apps.engine_core.jobs.store import JobDuplicate

    store = JobStore(tmp_path / "unknown.db", boot_id="boot-u", owner_pid=os.getpid())
    try:
        payload = {"executor": "modal", "stable_ids": ["t-u"], "tier": "M"}
        lost = store.enqueue(JOB_KIND, payload)
        store.claim_queued()
        lost = store.finish(lost["id"], "unknown", error="engine restarted")
        active = store.enqueue(JOB_KIND, payload)

        with pytest.raises(JobDuplicate) as refused:
            store.resolve_and_requeue(
                lost["id"],
                expect_status="unknown",
                expect_attempt=lost["attempt"],
                resolution="failed",
                resolution_error="reconciled",
                conflicts=lambda rows: covering_job(rows, payload, default_data_dir=tmp_path),
            )
        assert refused.value.existing["id"] == active["id"]
        assert store.get(lost["id"]) == lost
        # Control: with the active job gone, the same call goes through.
        store.cancel_queued(active["id"])
        requeued = store.resolve_and_requeue(
            lost["id"],
            expect_status="unknown",
            expect_attempt=lost["attempt"],
            resolution="failed",
            resolution_error="reconciled",
            conflicts=lambda rows: covering_job(rows, payload, default_data_dir=tmp_path),
        )
        assert requeued["status"] == "queued"
    finally:
        store.close()


# ----- partial coverage (Codex P2 on 3092938b2) -------------------------------
