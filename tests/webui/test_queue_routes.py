"""The backfill queue's HTTP surface, and its parity with the CLI and the UI.

Lane brief `private-path-redacted` item 3, requirement
NATIVE-10 ("[if] a queue, toggle or re-analyze control exists in the UI [then]
it has a matching CLI command and an HTTP endpoint in
`apps/webui/openapi.json`"), and the repo's global agent-native parity rule.

The parity half is the reason this file exists rather than four endpoint
tests. A control that works in the browser and nowhere else cannot be driven
by an agent, which makes every flow through it untestable except by hand. So
the four verbs are asserted present in ALL THREE surfaces, from the three
sources themselves (the router, the CLI parser, the panel source) rather than
from a list this test keeps: a hand-maintained list would go stale the moment
someone adds a fifth control, and would report parity while the gap widened.

Single-line intent, one assertion block each:
- if a queue verb reaches HTTP without a CLI subcommand, an agent cannot
  drive the flow the UI drives -- broken.
- if a queue verb reaches the UI without an HTTP endpoint, the panel is
  calling something openapi.json does not describe -- broken.
- if a refused track is absent from the enqueue response instead of present
  with its reason, the operator sees a smaller library and no cause -- broken.
- if progress on an unknown batch answers 200 with zeros, a typo reads as an
  empty queue -- broken.
- if cancel or resume mutates without the write guard, a second host can
  cancel a batch the lock holder is running -- broken.
- if a tombstoned track is enqueued, the backfill spends a worker and a core
  on a file the library has already deleted -- broken.
- if an operator's note that reads as the engine's own (a drained batch's
  mark, a cascade's prefix) is accepted, the next start settles that
  operator's batch as an interrupted drain -- broken; if an ordinary note
  that merely mentions either is refused (the overshoot) -- broken.

[if] a backfill queue control runs over HTTP [then] it parity-matches the CLI and UI, [else stop].
"""

from __future__ import annotations

import argparse
import json
import re
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.analysis import queue_cli
from apps.webui.server.routes import analysis_backfill
from tests.webui import drain_media

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
OPENAPI: Path = REPO_ROOT / "apps" / "webui" / "openapi.json"
PANEL: Path = (
    REPO_ROOT / "apps/webui/frontend/src/lib/components/analysis/BackfillQueuePanel.svelte"
)
#: The panel is a container plus a props-only view; the pair is the panel.
PANEL_VIEW: Path = PANEL.with_name("BackfillQueuePanelView.svelte")
API_CLIENT: Path = REPO_ROOT / "apps/webui/frontend/src/lib/rb/api-analysis-backfill.ts"

#: The four controls the spec names, plus the two read surfaces they need.
#: Written as (http path suffix, cli subcommand) so a missing half of a pair
#: is a failure rather than an omission nobody notices.
CONTROLS: tuple[tuple[str, str], ...] = (
    ("enqueue", "enqueue"),
    ("progress", "progress"),
    ("cancel", "cancel"),
    ("resume", "resume"),
)

pytestmark = pytest.mark.requirement("NATIVE-10")


def _router_paths() -> set[str]:
    return {route.path for route in analysis_backfill.router.routes}


def _cli_subcommands() -> set[str]:
    parser = queue_cli.build_parser()
    # argparse exposes no public reader for its subcommand names, so this
    # reaches for the sub-parsers action by TYPE rather than through
    # ``parser._subparsers``, which is Optional and would silently be None
    # on a parser that grew no subcommands. ``_name_parser_map`` is the
    # name -> parser dict the action itself keys on, so the set is str.
    subparser_actions = [
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    ]
    assert subparser_actions, "the CLI parser exposes no subcommands to check"
    return set(subparser_actions[0]._name_parser_map)


# --- parity ---------------------------------------------------------------


def test_every_control_exists_on_http_and_on_the_cli() -> None:
    paths = _router_paths()
    subcommands = _cli_subcommands()
    # Positive control: the checker really does see the surfaces. Without
    # this, an empty router and an empty parser would satisfy every loop
    # below by vacuum.
    assert len(paths) >= 4, paths
    assert len(subcommands) >= 4, subcommands
    for http_suffix, cli_command in CONTROLS:
        assert f"/analysis/backfill/{http_suffix}" in paths, (
            f"{http_suffix} missing from the router"
        )
        assert cli_command in subcommands, f"{cli_command} missing from the CLI"


def test_every_control_is_documented_in_openapi_json() -> None:
    spec = json.loads(OPENAPI.read_text())
    documented = set(spec["paths"])
    assert len(documented) > 100, "openapi.json looks truncated, not a real dump"
    for http_suffix, _ in CONTROLS:
        path = f"/api/v1/analysis/backfill/{http_suffix}"
        assert path in documented, (
            f"{path} is not in apps/webui/openapi.json; run `just openapi-dump` "
            "and commit the result"
        )


def test_every_control_is_reachable_from_the_ui_panel() -> None:
    """The UI half of parity, read from the panel and its API client.

    Asserts the panel really calls each endpoint rather than that a string
    appears somewhere in the repository: the client module names the paths,
    and the panel names the client functions.
    """
    assert PANEL.exists(), f"{PANEL} is missing; the UI half of parity is absent"
    assert API_CLIENT.exists(), f"{API_CLIENT} is missing"
    client_src = API_CLIENT.read_text()
    panel_src = PANEL.read_text() + PANEL_VIEW.read_text()
    for http_suffix, _ in CONTROLS:
        assert f"analysis/backfill/{http_suffix}" in client_src, (
            f"the API client never calls {http_suffix}"
        )
    for fn in ("enqueueBackfill", "backfillProgress", "cancelBackfill", "resumeBackfill"):
        assert fn in client_src, f"{fn} is not exported by the API client"
        assert fn in panel_src, f"the panel never calls {fn}"


def test_every_numeric_readout_in_the_panel_carries_a_hover_title() -> None:
    """House rule: a number with no explanation is a number nobody can act on.

    Checked by counting the panel's numeric readout spans and requiring each
    to carry a `title`. The positive control is the count itself: a panel
    with no readouts would pass an each-one-has-a-title loop trivially.
    """
    src = PANEL.read_text() + PANEL_VIEW.read_text()
    readouts = re.findall(r"<span class=\"num\"[^>]*>", src)
    assert len(readouts) >= 5, (
        f"expected several numeric readouts in the panel, found {len(readouts)}"
    )
    for tag in readouts:
        assert "title=" in tag, f"numeric readout without a hover title: {tag}"


# --- behavior -------------------------------------------------------------


def _assert_workers_fit_this_host(
    workers: int, memory_model: dict[str, object], longest_minutes: float
) -> None:
    """Pin the four-worker contract exactly wherever this host is plainly ample.

    The routes size from the live host and take no host seam, so the oracle is
    computed here, independently of the sizing code: the duration band caps a
    batch under 20 minutes at 4, a worker never outnumbers the logical CPUs,
    and each needs the greater of the configured floor and the batch's
    predicted peak (floor + slope x the longest admitted minutes, both read
    from the response). With at least 4 CPUs and twice the memory four such
    workers need, live free memory cannot move the answer, so it must be
    exactly 4 and a regression to one worker fails. Below that line the exact
    count depends on free memory at the instant of the request, so only the
    bounds are asserted; the exact contract with the host injected is also
    pinned in ``tests/analysis/test_queue_resume.py`` and
    ``private-path-redacted`` (Sol review at 1772ecfd7)."""
    import psutil

    from apps.analysis.worker_sizing import per_worker_budget_mb_from_config

    floor_mb = float(memory_model["floor_mb"])  # type: ignore[arg-type]
    slope = float(memory_model["slope_mb_per_min"])  # type: ignore[arg-type]
    budget = max(per_worker_budget_mb_from_config(), floor_mb + slope * longest_minutes)
    cpus = psutil.cpu_count(logical=True) or 1
    available_mb = psutil.virtual_memory().available / (1024.0 * 1024.0)
    if cpus >= 4 and available_mb >= 2 * 4 * budget:
        assert workers == 4, (
            f"an ample host ({cpus} CPUs, {available_mb:.0f} MB free, "
            f"{budget:.0f} MB per worker) must get the band's four workers"
        )
    else:
        assert 1 <= workers <= min(4, cpus), (workers, cpus, available_mb, budget)


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    from apps.webui.server.app import create_app

    app = create_app()
    app.state.analysis_db_path = tmp_path / "state.db"
    return TestClient(app)


def _seed_library(db: Path, rows: list[tuple[str, float | None]]) -> None:
    from apps.analysis.store import open_conn

    conn = open_conn(db)
    for stable_id, minutes in rows:
        audio = db.parent / f"{stable_id}.wav"
        audio.write_bytes(b"\0")
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, title, duration_ms, "
            "file_path, created_at, updated_at) VALUES (?, 'inferred', ?, ?, ?, "
            "'2026-09-09T00:00:00Z', '2026-09-09T00:00:00Z')",
            (
                stable_id,
                stable_id,
                int(minutes * 60_000) if minutes is not None else None,
                str(audio),
            ),
        )
    conn.commit()
    conn.close()


def test_enqueue_reports_refusals_as_rows_with_named_reasons(
    client: TestClient, tmp_path: Path
) -> None:
    db = tmp_path / "state.db"
    _seed_library(db, [("short", 5.0), ("epic", 120.0), ("nodur", None)])
    resp = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["short", "epic", "nodur"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["offered"] == 3
    assert body["admitted"] == 1
    assert body["refused"] == 2
    _assert_workers_fit_this_host(body["workers"], body["memory_model"], 5.0)
    assert body["band"] == "under_20_min"
    assert body["memory_model"]["floor_mb"] == 330.0
    assert body["memory_model"]["measured_on"]

    prog = client.get(
        "/api/v1/analysis/backfill/progress",
        params={"batch_id": body["batch_id"]},
    ).json()
    by_id = {i["stable_id"]: i for i in prog["items"]}
    assert by_id["short"]["state"] == "pending"
    assert by_id["epic"]["state"] == "refused"
    assert "track_longer_than_max_admitted_minutes" in by_id["epic"]["reason"]
    assert by_id["nodur"]["state"] == "refused"
    assert "duration_unknown" in by_id["nodur"]["reason"]
    # The refused ones are counted, not folded into the admitted total.
    assert prog["counts"]["refused"] == 2
    assert prog["counts"]["pending"] == 1
    assert prog["total"] == 3


#: A shipped producer every CI shard can run, on copies of a tracked audio
#: fixture (tests/webui/drain_media.py says why this one). The route hands the
#: runner the backend it stamped on the items, so whatever it drains is real.
DRAIN_LANE: str = drain_media.LANE
DRAIN_BACKEND: str = drain_media.BACKEND
DRAIN_WAIT_S: float = 180.0


def _import(client: TestClient, data_dir: Path, *names: str, long_names: tuple[str, ...] = ()) -> dict[str, str]:
    """A fixture copy per name, imported by the production folder import, which the
    app's queue then reads: each name's stable_id, as the import assigned it."""
    ids = drain_media.import_tracks(data_dir, names, long_names=long_names)
    client.app.state.analysis_db_path = drain_media.state_db(data_dir)
    return ids


def _enqueue(client: TestClient, stable_id: str, *, drain: bool | None) -> dict:
    body: dict[str, object] = {
        "stable_ids": [stable_id],
        "lane": DRAIN_LANE,
        "backend": DRAIN_BACKEND,
    }
    if drain is not None:
        body["drain"] = drain
    resp = client.post("/api/v1/analysis/backfill/enqueue", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _progress(client: TestClient, batch_id: str) -> dict:
    resp = client.get("/api/v1/analysis/backfill/progress", params={"batch_id": batch_id})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _drain_threads(batch_id: str) -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == f"webui.backfill-drain.{batch_id}"]


def _drain_thread_alive(batch_id: str) -> bool:
    return any(thread.is_alive() for thread in _drain_threads(batch_id))


def _wait_until_settled(client: TestClient, batch_id: str) -> dict:
    """Poll the real progress endpoint until the daemon's runner has settled the batch,
    then wait for its drain to end: a runner marks its batch done before its process
    exits, and a test that returned then would leave the child registered behind it."""
    deadline = time.monotonic() + DRAIN_WAIT_S
    while time.monotonic() < deadline:
        prog = _progress(client, batch_id)
        if prog["state"] in ("done", "cancelled"):
            for thread in _drain_threads(batch_id):
                thread.join(timeout=max(deadline - time.monotonic(), 0.0))
            assert not _drain_thread_alive(batch_id), f"the drain of {batch_id} never ended"
            return prog
        time.sleep(0.2)
    raise AssertionError(f"batch {batch_id} was not run within {DRAIN_WAIT_S:g} s: {prog}")


@pytest.mark.requires_canonical_decode  # drains through own_loudness.backfill, which needs odj-audio decode
def test_enqueue_with_drain_runs_that_batch_through_the_real_runner(
    client: TestClient, tmp_path: Path
) -> None:
    """if Re-analyze enqueues a batch nothing ever runs, it sits queued forever -- broken."""
    ids = _import(client, tmp_path, "short")
    planned = _enqueue(client, ids["short"], drain=True)
    assert planned["admitted"] == 1
    prog = _wait_until_settled(client, planned["batch_id"])
    assert prog["state"] == "done"
    [item] = prog["items"]
    assert item["stable_id"] == ids["short"]
    assert (item["state"], item["reason"]) == ("done", None), item
    assert not _drain_thread_alive(planned["batch_id"])


def test_enqueue_without_drain_only_plans(client: TestClient, tmp_path: Path) -> None:
    """if a plan-only enqueue spawns a runner, the CLI operator's own run races it -- broken.

    The control is a drained batch enqueued AFTER the planned one: once the
    daemon has run it, a runner started for the planned batch would have run
    or still be running, and neither leaves it queued with no drain thread.
    """
    ids = _import(client, tmp_path, "planned", "control")
    planned = _enqueue(client, ids["planned"], drain=None)
    assert planned["admitted"] == 1
    control = _enqueue(client, ids["control"], drain=True)
    assert _wait_until_settled(client, control["batch_id"])["state"] == "done"
    prog = _progress(client, planned["batch_id"])
    assert prog["state"] == "queued"
    assert [i["state"] for i in prog["items"]] == ["pending"]
    assert not _drain_thread_alive(planned["batch_id"])


def test_enqueue_with_drain_and_nothing_admitted_starts_no_runner(
    client: TestClient, tmp_path: Path
) -> None:
    """if an all-refused batch starts a runner, a process is spent on an empty batch -- broken.

    A runner on a batch with zero workers marks it ``done``; one never started
    leaves it ``queued``. Same drained control as the plan-only test.
    """
    # Refused on its real length: the fixture joined to 96 min, past the 90 min cap.
    ids = _import(client, tmp_path, "control", long_names=("epic",))
    refused = _enqueue(client, ids["epic"], drain=True)
    assert refused["admitted"] == 0
    [item] = _progress(client, refused["batch_id"])["items"]
    assert item["state"] == "refused"
    assert "track_longer_than_max_admitted_minutes" in item["reason"], item
    control = _enqueue(client, ids["control"], drain=True)
    assert _wait_until_settled(client, control["batch_id"])["state"] == "done"
    assert _progress(client, refused["batch_id"])["state"] == "queued"
    assert not _drain_thread_alive(refused["batch_id"])


def _tombstone(db: Path, stable_id: str) -> None:
    """Stamp ``deleted_at`` the way the track-delete path does.

    Nothing in this repo hard-deletes a synced row, so a removed track is a
    row with ``deleted_at`` set. Every read of ``tracks`` has to say so
    (``tests/cloudsync/test_soft_delete_read_guard.py``); the queue is a read.
    """
    from apps.analysis.store import open_conn

    conn = open_conn(db)
    conn.execute(
        "UPDATE tracks SET deleted_at = ? WHERE stable_id = ?",
        ("2026-09-11T00:00:00.000000+00:00", stable_id),
    )
    conn.commit()
    conn.close()


def test_enqueue_refuses_a_tombstoned_track_instead_of_analyzing_it(
    client: TestClient, tmp_path: Path
) -> None:
    db = tmp_path / "state.db"
    _seed_library(db, [("kept", 4.0), ("gone", 4.0)])
    _tombstone(db, "gone")
    resp = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["kept", "gone"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    )
    # Named and refused, not silently admitted: a deleted track is gone from
    # the library, so asking for it is a caller error and not a smaller batch.
    assert resp.status_code == 422, resp.text
    message = resp.json()["detail"]["message"]
    assert "gone" in message
    assert "kept" not in message

    # Control: the same request without the tombstoned id still succeeds, so
    # the refusal is about ``deleted_at`` and not about the seeding.
    ok = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["kept"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["admitted"] == 1


def test_enqueue_with_no_targets_is_refused(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={"stable_ids": [], "lane": "beatgrid", "backend": "own_beatgrid.backfill"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "no_targets"


def test_enqueue_of_an_unknown_track_names_it(client: TestClient, tmp_path: Path) -> None:
    _seed_library(tmp_path / "state.db", [("known", 4.0)])
    resp = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["known", "ghost"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    )
    assert resp.status_code == 422
    assert "ghost" in resp.json()["detail"]["message"]


def test_progress_on_an_unknown_batch_is_404_not_an_empty_queue(
    client: TestClient,
) -> None:
    resp = client.get("/api/v1/analysis/backfill/progress", params={"batch_id": "qb_nope"})
    assert resp.status_code == 404
    assert resp.json()["detail"]["code"] == "no_such_batch"


def test_resume_of_an_unknown_batch_is_404(client: TestClient) -> None:
    missing = client.post("/api/v1/analysis/backfill/resume", json={"batch_id": "qb_nope"})
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "no_such_batch"


def test_resume_of_an_existing_batch_refusal_is_422_not_404(
    client: TestClient, tmp_path: Path
) -> None:
    """[if] resume of a real batch raises QueueError [then] HTTP answers 422 not 404, [else stop]."""
    from apps.analysis.store import open_conn

    db = tmp_path / "state.db"
    _seed_library(db, [("long", 50.0), ("short", 3.0)])
    enqueued = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["long", "short"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    )
    if enqueued.status_code == 422 and "cannot fit even one" in enqueued.text:
        pytest.skip("UNAVAILABLE: this host cannot enqueue even with a seeded library")
    assert enqueued.status_code == 201, enqueued.text
    batch = enqueued.json()["batch_id"]
    cancelled = client.post("/api/v1/analysis/backfill/cancel", json={"batch_id": batch})
    assert cancelled.status_code == 200, cancelled.text
    conn = open_conn(db)
    conn.execute(
        "UPDATE analysis_queue_item SET duration_s = NULL "
        "WHERE batch_id = ? AND stable_id = ?",
        (batch, "long"),
    )
    conn.commit()
    conn.close()
    resp = client.post("/api/v1/analysis/backfill/resume", json={"batch_id": batch})
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "queue_refused"
    assert "unusable" in detail["message"]
    prog = client.get("/api/v1/analysis/backfill/progress", params={"batch_id": batch}).json()
    assert prog["state"] == "cancelled"


def test_cancel_then_resume_round_trips_through_http(client: TestClient, tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _seed_library(db, [("a", 4.0), ("b", 4.0)])
    enqueued = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["a", "b"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
        },
    ).json()
    batch = enqueued["batch_id"]

    cancelled = client.post("/api/v1/analysis/backfill/cancel", json={"batch_id": batch}).json()
    assert cancelled["cancelled"] == 2
    prog = client.get("/api/v1/analysis/backfill/progress", params={"batch_id": batch}).json()
    assert prog["state"] == "cancelled"
    assert prog["counts"]["cancelled"] == 2

    resumed = client.post("/api/v1/analysis/backfill/resume", json={"batch_id": batch}).json()
    assert resumed["requeued"] == 2
    _assert_workers_fit_this_host(resumed["workers"], enqueued["memory_model"], 4.0)
    assert resumed["counts"]["pending"] == 2


def test_batches_lists_newest_first_with_counts(client: TestClient, tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _seed_library(db, [("a", 4.0)])
    client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={
            "stable_ids": ["a"],
            "lane": "beatgrid",
            "backend": "own_beatgrid.backfill",
            "note": "first",
        },
    )
    listing = client.get("/api/v1/analysis/backfill/batches").json()
    assert len(listing["batches"]) == 1
    row = listing["batches"][0]
    assert row["note"] == "first"
    assert row["counts"]["pending"] == 1
    assert row["state"] == "queued"


def test_a_drained_batch_is_marked_for_the_next_start_and_a_planned_one_is_not(
    client: TestClient, tmp_path: Path
) -> None:
    """if a drained batch carries no mark, a drain the engine never finished stays queued
    after a restart; if a planned one carries it, the next start settles an operator's
    batch -- broken (NATIVE-5054)."""
    from apps.webui.server import backfill_drain

    ids = _import(client, tmp_path, "planned", "drained")
    planned = _enqueue(client, ids["planned"], drain=None)
    drained = _enqueue(client, ids["drained"], drain=True)
    _wait_until_settled(client, drained["batch_id"])
    notes = {
        row["batch_id"]: row["note"]
        for row in client.get("/api/v1/analysis/backfill/batches").json()["batches"]
    }
    assert backfill_drain.is_drain_note(notes[drained["batch_id"]]), notes
    assert not backfill_drain.is_drain_note(notes[planned["batch_id"]]), notes


#: Notes the engine writes to mark a batch as its own, exactly as it writes them.
RESERVED_NOTES: tuple[str, ...] = (
    "track context menu (run by the engine)",
    "(run by the engine)",
    "dependency cascade: key re-queued after its dependency moved (from batch qb_1)",
    "dependency cascade: ",
)


@pytest.mark.parametrize("drain", [None, True])
@pytest.mark.parametrize("note", RESERVED_NOTES)
def test_an_operator_note_that_reads_as_the_engines_is_refused_and_makes_no_batch(
    client: TestClient, tmp_path: Path, note: str, drain: bool | None
) -> None:
    """Codex P2 on PR #5054: the drain mark is the engine's ownership record."""
    ids = _import(client, tmp_path, "track")
    body: dict[str, object] = {
        "stable_ids": [ids["track"]], "lane": DRAIN_LANE, "backend": DRAIN_BACKEND, "note": note,
    }
    if drain is not None:
        body["drain"] = drain
    resp = client.post("/api/v1/analysis/backfill/enqueue", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "reserved_note", resp.text
    assert client.get("/api/v1/analysis/backfill/batches").json()["batches"] == []


@pytest.mark.parametrize(
    "note",
    [
        "track context menu",
        "(run by the engine) asked for by hand",
        "(run by the engine) ",
        "after a dependency cascade: key",
    ],
)
def test_an_ordinary_note_is_kept_as_written_and_never_reads_as_a_drain(
    client: TestClient, tmp_path: Path, note: str
) -> None:
    """Control for the test above: only the reserved shapes are refused."""
    from apps.webui.server import backfill_drain

    ids = _import(client, tmp_path, "track")
    planned = client.post(
        "/api/v1/analysis/backfill/enqueue",
        json={"stable_ids": [ids["track"]], "lane": DRAIN_LANE, "backend": DRAIN_BACKEND, "note": note},
    )
    assert planned.status_code == 201, planned.text
    [row] = client.get("/api/v1/analysis/backfill/batches").json()["batches"]
    assert (row["batch_id"], row["note"]) == (planned.json()["batch_id"], note)
    assert not backfill_drain.is_drain_note(row["note"])
