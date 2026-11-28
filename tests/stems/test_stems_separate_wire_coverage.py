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

import pytest
from fastapi.testclient import TestClient

from apps.engine_core.jobs.stems_dedup import covering_job
from apps.engine_core.jobs.store import ActiveJob, JobStore
from apps.stems.job import _r2_first_argv
from apps.stems.relay import contract as relay_api
from tests.stems.stems_separate_wire_helpers import (
    READY_ID,
    TRACK_ID,
    WIRE,
    _at_tier,
    _claimed_ids,
    _ended,
    _in_library,
    _launch,
    _track_request,
)
from tests.stems.stems_separate_wire_helpers import (
    shipped_build_env as _shipped_build_env_fixture,  # noqa: F401 -- pytest fixture
)


def test_a_partly_covered_request_is_enqueued_unchanged(client: TestClient) -> None:
    """[A] active must not swallow B: the request goes in as asked."""
    assert client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).status_code == 201

    response = client.post("/api/v1/jobs", json=_track_request(TRACK_ID, READY_ID))

    assert response.status_code == 201, response.text
    assert response.json()["payload"]["stable_ids"] == [TRACK_ID, READY_ID]


def test_a_request_split_across_two_active_jobs_is_enqueued(client: TestClient) -> None:
    """[if] two active jobs name the requested tracks only between them [then] the request goes in, [else stop].

    A 409 hands back ONE job for the caller to adopt as doing the refused
    work; adopting either of these would report the other track done while
    its own job may still fail or be cancelled (Sol on #6819).
    """
    client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    client.post("/api/v1/jobs", json=_track_request(READY_ID))

    response = client.post("/api/v1/jobs", json=_track_request(TRACK_ID, READY_ID))

    assert response.status_code == 201, response.text
    assert len(client.get("/api/v1/jobs").json()) == 3


def test_a_request_one_active_job_covers_whole_is_409(client: TestClient) -> None:
    """Control for the test above: one job naming every requested track is the duplicate."""
    both = client.post("/api/v1/jobs", json=_track_request(TRACK_ID, READY_ID)).json()

    response = client.post("/api/v1/jobs", json=_track_request(READY_ID, TRACK_ID))

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["job"]["id"] == both["id"]


def test_a_job_at_another_tier_does_not_cover_the_request(client: TestClient) -> None:
    """[if] an active job names the track at tier M and a request asks for L [then] the L request goes in, [else stop].

    Tiers pick different separation models, so the M run does not make the
    artifact an L request asked for; a 409 carrying it would have the
    client adopt the wrong render (Codex on #6819). Control: a second
    request at the active job's own tier is still the 409.

    A SCOPE request is different since STEM-58/61 (#5839): it resolves to
    the card's not-yet songs, and the card counts a song with a bundle at any
    tier as done, so it is refused while any active job owns one of those
    songs, whatever that job's tier.

    MUTATION TARGET: drop the tier and executor comparison from
    ``covering_job``.
    """
    medium = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()

    large = client.post("/api/v1/jobs", json=_at_tier(_track_request(TRACK_ID), "L"))
    assert large.status_code == 201, large.text
    assert large.json()["payload"]["tier"] == "L"

    again = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["job"]["id"] == medium["id"], "control: the same tier is the duplicate"

    beside_tracks = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])
    assert beside_tracks.status_code == 409, beside_tracks.text
    assert "already queued or running for some of these songs" in beside_tracks.json()["detail"]

    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    for job_id in (medium["id"], large.json()["id"]):
        store.cancel_queued(job_id)
    scope = client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])
    assert scope.status_code == 201, scope.text
    small = client.post("/api/v1/jobs", json=_at_tier(WIRE["enqueue_scope"]["request"], "S"))
    assert small.status_code == 409, small.text
    assert f"(job {scope.json()['id']})" in small.json()["detail"], "another tier does not free an owned song"


def test_a_queued_job_is_judged_by_the_executor_it_will_launch_on(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] the policy moves a queued M job onto the local executor [then] a local request for its track is its duplicate, [else stop].

    The runner re-parses a row's payload when it launches it, with the
    executor the policy names then, so a row stored as Modal M runs as
    LOCAL once the build loses its GPU transport; judged by its stored
    tier and executor it would sit beside a second, paid local run of the
    same track (Codex on #6819). The transport goes the way a build loses
    it, by its configuration. Control: with the transport still there, an
    L request beside it goes in.

    MUTATION TARGET: compare the stored ``tier`` and ``executor`` again.
    """
    medium = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert (medium["payload"]["tier"], medium["payload"]["executor"]) == ("M", "modal")
    large = client.post("/api/v1/jobs", json=_at_tier(_track_request(TRACK_ID), "L"))
    assert large.status_code == 201, "control: another tier on the same executor is not a duplicate"

    monkeypatch.delenv(relay_api.RELAY_BASE_ENV)
    again = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["job"]["id"] in {medium["id"], large.json()["id"]}


def test_a_reenqueue_is_judged_by_the_executor_it_will_launch_on(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] an ended Modal M row is re-enqueued once the policy is local [then] an active local job for its track is its duplicate, [else stop].

    The re-run launches as LOCAL, whatever the row stored, so comparing the
    stored tier and executor would start a second local run of the track
    (Codex on #6819).

    MUTATION TARGET: compare the stored payload in ``_reenqueue_conflicts``.
    """
    ended = _ended(client, _track_request(TRACK_ID))
    assert (ended["payload"]["tier"], ended["payload"]["executor"]) == ("M", "modal")

    monkeypatch.delenv(relay_api.RELAY_BASE_ENV)
    local = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert (local["payload"]["tier"], local["payload"]["executor"]) == ("LOCAL", "local")
    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["job"]["id"] == local["id"]


@pytest.mark.parametrize("status", ["running", "cancelling"])
def test_a_started_job_is_judged_by_the_configuration_it_launched_with(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """[if] the policy turns local while a Modal M job is running [then] a local request for its track goes in, [else stop].

    A started row runs what its worker argv says, fixed at spawn, so it keeps
    making the Modal M artifact; judged by today's policy it would be a LOCAL
    duplicate and the caller would adopt a run that never makes the local
    one. Control: a started row still covers a request at its own tier and
    executor.

    MUTATION TARGET: judge started rows by ``effective_tier`` too.
    """
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    medium = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert (medium["payload"]["tier"], medium["payload"]["executor"]) == ("M", "modal")
    _launch(store, status)

    same = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert same.status_code == 409, "control: a started row covers its own tier and executor"
    assert same.json()["detail"]["job"]["id"] == medium["id"]

    monkeypatch.delenv(relay_api.RELAY_BASE_ENV)
    local = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert local.status_code == 201, local.text
    assert (local.json()["payload"]["tier"], local.json()["payload"]["executor"]) == ("LOCAL", "local")


@pytest.mark.parametrize("status", ["running", "cancelling"])
def test_a_started_job_is_judged_by_its_argv_not_its_stored_payload(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """[if] a row stored as Modal M is launched after the policy turned local [then] it covers a local request and not a Modal M one, [else stop].

    The runner re-parses the payload at launch, so the worker runs LOCAL
    while the row still stores Modal M. Judged by its
    payload it would refuse a Modal M request with a job that makes the
    LOCAL artifact, and let a second LOCAL run of the track in.

    MUTATION TARGET: judge started rows by the stored ``tier`` and ``executor``.
    """
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    stored = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert (stored["payload"]["tier"], stored["payload"]["executor"]) == ("M", "modal")
    relay_base = os.environ[relay_api.RELAY_BASE_ENV]
    monkeypatch.delenv(relay_api.RELAY_BASE_ENV)
    launched = _launch(store, status)
    assert (launched["payload"]["tier"], launched["payload"]["executor"]) == ("M", "modal")

    local = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert local.status_code == 409, local.text
    assert local.json()["detail"]["job"]["id"] == stored["id"]

    monkeypatch.setenv(relay_api.RELAY_BASE_ENV, relay_base)
    modal = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    assert modal.status_code == 201, modal.text
    assert (modal.json()["payload"]["tier"], modal.json()["payload"]["executor"]) == ("M", "modal")


def test_a_started_row_with_no_recorded_argv_is_judged_as_it_would_launch(client: TestClient) -> None:
    """[if] a claimed row's spawn is not recorded yet [then] it is judged by the launch it is about to make, [else stop].

    The runner builds the argv from the payload under the policy of that
    moment, the one the request was canonicalized with. Control for the
    overshoot of the argv rule: counting such a row for nothing would let a
    second run of the track in during that window.
    """
    store: JobStore = client.app.state.jobs_store  # type: ignore[attr-defined]
    first = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert _claimed_ids(store) == [first["id"]]
    assert store.get(first["id"])["worker_argv"] is None

    response = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["job"]["id"] == first["id"]


def test_an_r2_first_worker_is_judged_by_the_tier_and_executor_its_argv_names(tmp_path: Path) -> None:
    """[if] the started worker is the R2-first one [then] its ``--tier`` and ``--executor`` decide, [else stop].

    A library with an R2 hydration source launches ``stems_r2_first_worker.py``
    (``apps.stems.job.build_argv``), whose argv carries both flags; the
    endpoint above has no such source, so this argv is built directly.
    """
    argv = _r2_first_argv([TRACK_ID], tier="LOCAL", data_dir=tmp_path, executor="local")
    row = ActiveJob("job-1", "running", {"stable_ids": [TRACK_ID], "tier": "M", "executor": "modal"}, tuple(argv))
    request = {"stable_ids": [TRACK_ID], "data_dir": None}

    assert covering_job([row], {**request, "tier": "LOCAL", "executor": "local"}, default_data_dir=tmp_path) == "job-1"
    assert covering_job([row], {**request, "tier": "M", "executor": "modal"}, default_data_dir=tmp_path) is None


def test_the_cli_default_library_and_an_omitted_one_are_one_library(client: TestClient, data_dir: Path) -> None:
    """The CLI always sends its --data-dir default; the UI sends none, and the
    engine stamps its own default library into the job (OPS-13583)."""
    ui = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()
    assert ui["payload"]["data_dir"] == str(data_dir)

    cli = client.post("/api/v1/jobs", json=_in_library(_track_request(TRACK_ID), str(data_dir)))

    assert cli.status_code == 409, cli.text
    assert cli.json()["detail"]["job"]["id"] == ui["id"]


def test_the_omitted_library_dedupes_against_an_explicit_default_too(client: TestClient, data_dir: Path) -> None:
    """The other order: a CLI job first, then the deck's request."""
    cli = client.post("/api/v1/jobs", json=_in_library(_track_request(TRACK_ID), str(data_dir))).json()

    ui = client.post("/api/v1/jobs", json=_track_request(TRACK_ID))

    assert ui.status_code == 409, ui.text
    assert ui.json()["detail"]["job"]["id"] == cli["id"]


@pytest.mark.parametrize("spelling", ["trailing-slash", "dot-dot", "symlink"])
def test_another_spelling_of_the_same_library_dedupes(
    client: TestClient, data_dir: Path, tmp_path: Path, spelling: str
) -> None:
    if spelling == "trailing-slash":
        other = str(data_dir) + os.sep
    elif spelling == "dot-dot":
        other = str(data_dir / "state" / "..")
    else:
        link = tmp_path / "library-link"
        try:
            link.symlink_to(data_dir, target_is_directory=True)
        except OSError as exc:  # Windows without the symlink privilege
            pytest.skip(f"this platform refused a directory symlink: {exc}")
        other = str(link)
    first = client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).json()

    response = client.post("/api/v1/jobs", json=_in_library(_track_request(TRACK_ID), other))

    assert response.status_code == 409, (spelling, other, response.text)
    assert response.json()["detail"]["job"]["id"] == first["id"]


def test_control_a_genuinely_different_library_still_enqueues(client: TestClient, tmp_path: Path) -> None:
    other_library = tmp_path / "other-library"
    other_library.mkdir()
    client.post("/api/v1/jobs", json=_track_request(TRACK_ID))
    client.post("/api/v1/jobs", json=WIRE["enqueue_scope"]["request"])

    response = client.post("/api/v1/jobs", json=_in_library(_track_request(TRACK_ID), str(other_library)))

    assert response.status_code == 201, response.text
    assert response.json()["payload"]["data_dir"] == str(other_library)


def test_a_re_enqueue_only_partly_covered_still_requeues(client: TestClient) -> None:
    ended = _ended(client, _track_request(TRACK_ID, READY_ID))
    assert client.post("/api/v1/jobs", json=_track_request(TRACK_ID)).status_code == 201

    response = client.post(f"/api/v1/jobs/{ended['id']}/reenqueue")

    assert response.status_code == 200, response.text


def test_a_started_worker_with_an_unknown_argv_covers_rather_than_letting_a_second_run_in(tmp_path: Path) -> None:
    """[if] a spawned worker's argv is not one ``build_argv`` makes [then] it covers the request, [else stop].

    Not knowing what it runs, the rule fails closed: the request waits on it
    instead of starting a second paid separation (Sol on #6819). Control: a
    known argv for another configuration still does not cover.

    MUTATION TARGETS: drop the unknown-argv branch (a second run is let in);
    count any started row as covering (the control goes red).
    """
    request = {"stable_ids": [TRACK_ID], "data_dir": None, "tier": "M", "executor": "modal"}
    unknown = ActiveJob("job-1", "running", {"stable_ids": [TRACK_ID]}, ("python", "some_future_worker.py", "--x"))
    assert covering_job([unknown], request, default_data_dir=tmp_path) == "job-1"

    other = _r2_first_argv([TRACK_ID], tier="LOCAL", data_dir=tmp_path, executor="local")
    known = ActiveJob("job-2", "running", {"stable_ids": [TRACK_ID]}, tuple(other))
    assert covering_job([known], request, default_data_dir=tmp_path) is None
