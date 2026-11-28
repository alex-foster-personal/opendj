"""Toggle ABA and combined-write regressions for PR #1549.

[if] any toggle CAS or combined-write finding from PR #1549 recurs [then] fail, [else stop].

Split from ``test_review_regressions.py`` at the toggle/concurrency seam
(#11007, parent #1390).
"""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from apps.analysis import selection
from apps.webui.server.routes.analysis_source import _commit_default_or_compensate
from tests.analysis_contract.conftest import own_record
from tests.analysis_contract.test_review_regressions_support import (
    _AGENT_JOIN_TIMEOUT_S,
    _app_on,
    _bare_db,
    _request_toggle_barrier,
    _run_agent,
    _wait_for_request_toggle,
)

pytestmark = pytest.mark.requirement("NATIVE-04")

# -----------------------------------------------------------------------------
# P1/P2: toggle ABA and a combined write's partial-success failure mode
# -----------------------------------------------------------------------------


def test_expected_toggle_revision_over_http_closes_the_aba_gap(tmp_path) -> None:
    """discussion_r3974993963 P1 BLOCKING, HTTP half, reproduced first: a
    rollback that captured the revision its own switch-set PUT landed at
    must be refused once the toggle round-trips own -> rbx -> own before the
    rollback runs, even though the CURRENT value equals what it still names
    in `expected_toggle`.
    """
    path, conn = _bare_db(tmp_path)
    conn.close()
    app = _app_on(path)
    try:
        with TestClient(app) as client:
            first = client.put("/api/v1/analysis/source", json={"lane": "key", "toggle": "own"}).json()
            revision = first["lanes"]["key"]["toggle_revision"]
            # An external agent's own PUTs, unrelated to the rollback below.
            client.put("/api/v1/analysis/source", json={"lane": "key", "toggle": "rbx"})
            client.put("/api/v1/analysis/source", json={"lane": "key", "toggle": "own"})

            stale = client.put(
                "/api/v1/analysis/source",
                json={
                    "lane": "key",
                    "toggle": "unset",
                    "expected_toggle": "own",
                    "expected_toggle_revision": revision,
                },
            )
            assert stale.status_code == 409
            after = client.get("/api/v1/analysis/source").json()
            assert after["lanes"]["key"]["toggle"] == "own", (
                "the ABA-stale rollback must not erase the external agent's newer decision"
            )

            # Mutate-both-directions control: the identical rollback, given
            # the CURRENT revision instead of the stale one, must succeed.
            current_revision = after["lanes"]["key"]["toggle_revision"]
            fresh = client.put(
                "/api/v1/analysis/source",
                json={
                    "lane": "key",
                    "toggle": "unset",
                    "expected_toggle": "own",
                    "expected_toggle_revision": current_revision,
                },
            )
            assert fresh.status_code == 200
            assert fresh.json()["lanes"]["key"]["toggle"] == "unset"
    finally:
        selection.reset_toggles()


def test_a_combined_write_that_fails_on_the_default_restores_the_toggle(
    tmp_path,
) -> None:
    """discussion_r3974993965 P2 BLOCKING, issue #3189: a combined PUT that
    cannot open the database writably must leave the toggle at its prior value
    and `toggle_revision` at launch state `0` because `_apply_toggle` is
    never reached.

    Since commit `3df9acb93` the route opens the writable connection before
    calling `_apply_toggle`, so a real `BEGIN EXCLUSIVE` lock held before any
    priming PUT blocks that open on migration work. The end state matches an
    uncompensated rollback (toggle `unset`, default `rbx`) but revision `0`
    correctly reports that no toggle write occurred. See
    `test_a_combined_write_compensation_bumps_toggle_revision` for the path
    where the toggle write lands and compensation bumps the counter to `2`.

    The failure is a REAL `sqlite3.OperationalError`: a second connection to
    the SAME file holds `BEGIN EXCLUSIVE` so the route's own write blocks for
    the real `busy_timeout` and then genuinely fails, no production code
    replaced (AGENTS.md's no-mocks contract).
    """
    path, conn = _bare_db(tmp_path)
    conn.close()
    app = _app_on(path)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            locker = sqlite3.connect(str(path), timeout=0.1)
            locker.execute("BEGIN EXCLUSIVE")
            try:
                resp = client.put(
                    "/api/v1/analysis/source",
                    json={"lane": "beatgrid", "toggle": "own", "default": "own"},
                )
            finally:
                locker.rollback()
                locker.close()
            assert resp.status_code == 503, resp.text[:300]  # busy is 503 since 0a0d095fb

            after = client.get("/api/v1/analysis/source").json()
            assert after["lanes"]["beatgrid"]["toggle"] == "unset", (
                "the toggle must still be at launch state because the open-time failure never reached `_apply_toggle`"
            )
            assert after["lanes"]["beatgrid"]["default"] == "rbx", "the durable half must not have taken effect either"
            # 3df9acb93: writable open precedes `_apply_toggle`, so an
            # open-time lock failure is not a toggle write and revision stays 0.
            assert after["lanes"]["beatgrid"]["toggle_revision"] == 0

            # Control: the SAME shape of PUT, with the lock released, applies
            # both halves normally - the fix must not refuse every combined
            # write, only fail closed when the durable path cannot open.
            ok = client.put(
                "/api/v1/analysis/source",
                json={"lane": "beatgrid", "toggle": "own", "default": "own"},
            )
            assert ok.status_code == 200
            assert ok.json()["lanes"]["beatgrid"] == {
                "default": "own",
                "toggle": "own",
                "toggle_revision": 1,
                "effective": "own",
            }
    finally:
        selection.reset_toggles()


def test_a_combined_write_compensation_bumps_toggle_revision(tmp_path) -> None:
    """issue #3189: when `_apply_toggle` has already run and the durable half
    fails, compensation is a second real `write_toggle` and clients must see
    revision 2 so they know to re-read after the rollback.

    Uses the production `_commit_default_or_compensate` helper with a genuine
    read-only SQLite connection so `set_default`/`commit` fail through SQLite,
    not through a mock or patched function.
    """
    path, conn = _bare_db(tmp_path)
    conn.close()
    app = _app_on(path)
    try:
        with TestClient(app) as client:
            prime = client.put("/api/v1/analysis/source", json={"lane": "beatgrid", "default": "rbx"})
            assert prime.status_code == 200

            toggle_write = selection.write_toggle("beatgrid", "own")
            assert toggle_write == selection.ToggleWrite(previous="unset", current="own", revision=1)

            ro = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            ro.execute("PRAGMA query_only = ON")
            try:
                with pytest.raises(sqlite3.Error):
                    _commit_default_or_compensate(ro, "beatgrid", "own", "own", toggle_write)
            finally:
                ro.close()

            after = client.get("/api/v1/analysis/source").json()
            assert after["lanes"]["beatgrid"]["toggle"] == "unset"
            assert after["lanes"]["beatgrid"]["default"] == "rbx"
            assert after["lanes"]["beatgrid"]["toggle_revision"] == 2, (
                "one write for the switch, one for the compensation"
            )
    finally:
        selection.reset_toggles()


def test_a_combined_write_that_fails_never_clobbers_a_concurrent_agent_change(
    tmp_path,
) -> None:
    """Mutate-both-directions control for discussion_r3974993965: the
    compensation must ONLY restore what THIS request's own write displaced.
    An agent's unrelated write landing in the failure window must survive.

    Real concurrency, not a fabricated call sequence: a second connection
    holds `BEGIN EXCLUSIVE` so the route's write genuinely blocks for the
    real `busy_timeout`, and a background thread calls the process-local
    `selection.write_toggle` directly (a real concurrent agent never goes
    through this same HTTP request, so simulating one as a plain function
    call on another thread is the real shape of that failure, not a stand-in
    for the route's own SQL). `sqlite3` releases the GIL while blocked on a
    busy connection, so the thread's write reliably lands inside the window.
    """
    path, conn = _bare_db(tmp_path)
    conn.close()
    app = _app_on(path)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            prime = client.put("/api/v1/analysis/source", json={"lane": "beatgrid", "default": "rbx"})
            assert prime.status_code == 200

            locker = sqlite3.connect(str(path), timeout=0.1)
            locker.execute("BEGIN EXCLUSIVE")
            locker.execute("INSERT INTO analysis_source_default (lane, source, updated_at) VALUES ('key', 'own', 'x')")

            with _request_toggle_barrier("beatgrid", "own") as (wrote, barrier_timeout_s):

                def _concurrent_agent() -> None:
                    _wait_for_request_toggle(wrote, "beatgrid", "own", timeout_s=barrier_timeout_s)
                    selection.write_toggle("beatgrid", "rbx")

                with _run_agent(_concurrent_agent):
                    resp = client.put(
                        "/api/v1/analysis/source",
                        json={"lane": "beatgrid", "toggle": "own", "default": "own"},
                    )
            locker.rollback()
            locker.close()
            assert resp.status_code == 503, resp.text[:300]  # busy is 503 since 0a0d095fb

            after = client.get("/api/v1/analysis/source").json()
            assert after["lanes"]["beatgrid"]["toggle"] == "rbx", (
                "a rollback that fires after a concurrent agent's own write must stand "
                "down, not clobber their newer value with this request's stale one"
            )
    finally:
        selection.reset_toggles()


def test_a_put_response_reports_its_own_write_not_a_concurrent_agents_later_one(
    tmp_path,
) -> None:
    """A PUT's `lanes[lane]` row must describe the write THIS request made.

    Reproduced first, against the webui unit suite: analysis-source.test.mjs
    "a failed switch never clobbers a concurrent agent-driven HTTP change
    during rollback" failed about 1 in 25 runs under load with "Missing
    expected rejection". A trace of a failing run showed the switch's own
    PUT answering `previous_toggle: rbx` (it displaced rbx and wrote own) but
    `toggle: unset, effective: rbx`, the AGENT's later write, re-read by a
    separate `source_state` call. The client adopted that as "no deck
    disagrees", skipped the refresh that should have failed, and resolved.

    Same real-concurrency shape as the test above: a second connection holds
    `BEGIN EXCLUSIVE` so the combined PUT's default commit blocks AFTER its
    toggle write, a thread lands an agent's toggle write inside that window,
    and the lock is released so the PUT then succeeds.
    """
    path, conn = _bare_db(tmp_path)
    conn.close()
    app = _app_on(path)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            prime = client.put("/api/v1/analysis/source", json={"lane": "beatgrid", "default": "rbx"})
            assert prime.status_code == 200

            # Released from the agent thread once its write has landed.
            locker = sqlite3.connect(str(path), timeout=0.1, check_same_thread=False)
            locker.execute("BEGIN EXCLUSIVE")
            agent_writes: list[selection.ToggleWrite | None] = []

            with _request_toggle_barrier("beatgrid", "own") as (wrote, barrier_timeout_s):

                def _concurrent_agent_then_release() -> None:
                    try:
                        _wait_for_request_toggle(wrote, "beatgrid", "own", timeout_s=barrier_timeout_s)
                        agent_writes.append(selection.write_toggle("beatgrid", "unset"))
                    finally:
                        locker.rollback()
                        locker.close()

                with _run_agent(_concurrent_agent_then_release):
                    resp = client.put(
                        "/api/v1/analysis/source",
                        json={"lane": "beatgrid", "toggle": "own", "default": "own"},
                    )
            assert resp.status_code == 200, resp.text[:300]

            # Precondition, not decoration: the agent's write must have
            # displaced THIS request's `own`, i.e. landed after its toggle
            # write and before its response. Anywhere else, this test proves
            # nothing and must say so rather than pass.
            (agent_write,) = agent_writes
            assert agent_write is not None and agent_write.previous == "own", agent_write

            assert resp.json()["previous_toggle"] == "unset"
            assert resp.json()["lanes"]["beatgrid"] == {
                "default": "own",
                "toggle": "own",
                "toggle_revision": agent_write.revision - 1,
                "effective": "own",
            }, "a PUT response must report its own write, not a concurrent agent's later one"

            # Control: the agent's write really is live, so the row above was
            # pinned to this request's write rather than read after the race.
            after = client.get("/api/v1/analysis/source").json()["lanes"]["beatgrid"]
            assert (after["toggle"], after["toggle_revision"]) == ("unset", agent_write.revision)
    finally:
        selection.reset_toggles()


def test_source_state_pins_only_the_written_lane_and_otherwise_reports_live(
    tmp_path,
) -> None:
    """`written` pins exactly one lane to the caller's own write; without it
    (a GET), every lane is the live state, value and revision as one pair."""
    _, conn = _bare_db(tmp_path)
    try:
        mine = selection.write_toggle("beatgrid", "own")
        selection.write_toggle("key", "own")
        agent = selection.write_toggle("beatgrid", "unset")
        assert mine is not None and agent is not None

        pinned = selection.source_state(conn, written=("beatgrid", mine))["lanes"]
        assert pinned["beatgrid"] == {
            "default": "rbx",
            "toggle": "own",
            "toggle_revision": mine.revision,
            "effective": "own",
        }
        assert pinned["key"]["toggle"] == "own", "pinning one lane must not touch another"

        live = selection.source_state(conn)["lanes"]["beatgrid"]
        assert live == {
            "default": "rbx",
            "toggle": "unset",
            "toggle_revision": agent.revision,
            "effective": "rbx",
        }, "a GET must keep reporting the live state, not any earlier write"
    finally:
        conn.close()
        selection.reset_toggles()
