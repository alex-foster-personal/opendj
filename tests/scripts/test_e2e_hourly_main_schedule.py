"""e2e.yml runs the gate on main's tip every hour, and the nightly tier on its own cron only.

ADR-NEW-e2e-opt-in-by-label (Mon 9 Nov 2026, issue #10534): a pull request's E2E is opt-in
by the `e2e` label, so the E2E that completes is this hourly schedule run. Main's push runs
completed 0 of 59 in the Mon 9 Nov sample (ship-mode trunk-tip-only cancels queued main runs).

Single-line intent:
  - [if] the hourly cron is dropped or lands on the hour [then] main has no completing E2E again, [else stop].
  - [if] the extended tier runs for the hourly cron [then] 24 nightly suites a day burn the e2e seats, [else stop].
  - [if] the extended tier stops running for the 04:17 cron [then] the nightly suite never runs, [else stop].
  - [if] an hourly run re-tests a commit a scheduled gate finished on [then] seats burn 40 min an hour, [else stop].
  - [if] an hourly run on a new commit re-tests what its diff cannot affect [then] seats burn, [else stop].
  - [if] a run that never ran the gate counts as finished [then] a new main commit is never tested, [else stop].
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts import ci_e2e_admission as admission
from scripts.ci_required_gate import DIFF_BASE_ENV

pytestmark = pytest.mark.requirement("DEVOPS-10534")

E2E = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "e2e.yml"
NIGHTLY_CRON = "17 4 * * *"
HOURLY_CRON = "47 * * * *"
REPO = "maintainer/music-dj-tools"
SHA = "744dcfc749475d1e5b819a172a8413a817641f81"
OLDER = "2f2a196ef6c1d5e0a7b3948f6d20c1e5b7a90d34"
RUNS_PATH = f"repos/{REPO}/actions/workflows/e2e.yml/runs?branch=main&event=schedule&status=completed&per_page=50"
HOURLY_RUN = admission.RunEvent(
    repository=REPO,
    event_name="schedule",
    run_event="",
    run_url="",
    head_sha="",
    pr_number="",
    pr_base="",
    schedule=HOURLY_CRON,
    sha=SHA,
)


def _workflow() -> dict:
    return yaml.safe_load(E2E.read_text(encoding="utf-8"))


def test_the_schedule_carries_the_nightly_and_the_hourly_cron() -> None:
    """[if] the hourly cron is dropped or lands on the hour [then] main has no completing E2E again, [else stop]."""
    crons = [entry["cron"] for entry in _workflow()[True]["schedule"]]
    assert crons == [NIGHTLY_CRON, HOURLY_CRON]
    minute, hour = HOURLY_CRON.split()[:2]
    assert hour == "*" and minute not in {"0", "23", "3", "13", "33", "43", "53", "11"}


def test_the_extended_tier_runs_for_the_nightly_cron_only() -> None:
    """[if] the extended tier runs for the hourly cron [then] 24 nightly suites a day burn the e2e seats, [else stop]."""
    condition = " ".join(str(_workflow()["jobs"]["extended"]["if"]).split())
    assert f"github.event_name == 'schedule' && github.event.schedule == '{NIGHTLY_CRON}'" in condition
    assert "(github.event_name == 'workflow_dispatch' && inputs.extended)" in condition
    assert "!cancelled()" in condition
    assert HOURLY_CRON not in condition


# ----- one finished scheduled gate per commit (issue #17178) -----


NAMED, ROOT = admission.GATE_JOBS


def _job(conclusion: str | None, started: str, completed: str, **overrides: Any) -> dict:
    job = {
        "name": NAMED,
        "status": "completed",
        "conclusion": conclusion,
        "started_at": started,
        "completed_at": completed,
    }
    return job | overrides


#: Run 50918530010's gate, as the API returned it: cut at the 40 min limit, reported `cancelled`.
AT_THE_LIMIT = _job("cancelled", "2026-12-21T22:50:52Z", "2026-12-21T23:31:15Z")
#: The other gate job of the same run, finished red.
ROOT_RED = _job("failure", "2026-12-21T22:50:52Z", "2026-12-21T23:31:00Z", name=ROOT)
CUT_SHORT = _job("cancelled", "2026-12-21T22:50:52Z", "2026-12-21T22:58:00Z")
SKIPPED = _job("skipped", "2026-12-21T22:50:52Z", "2026-12-21T22:50:52Z")


def _api(jobs_by_run: dict[int, list[dict]], calls: list[str], shas: dict[int, str] | None = None) -> admission.Api:
    """The reads the hourly makes. Oldest run first, so only the code's own sort finds the newest."""
    runs = [
        {
            "id": run_id,
            "created_at": f"2026-12-21T{run_id:02d}:50:00Z",
            "html_url": f"https://github.com/r/{run_id}",
            "head_sha": (shas or {}).get(run_id, SHA),
            # GitHub's own rule for the run: red as soon as one of its jobs is.
            "conclusion": "failure"
            if any(job["conclusion"] == "failure" for job in jobs_by_run[run_id])
            else "success",
        }
        for run_id in sorted(jobs_by_run)
    ]

    def api(path: str) -> Any:
        calls.append(path)
        if path == RUNS_PATH:
            return {"workflow_runs": runs}
        run_id = int(path.split("/actions/runs/")[1].split("/", maxsplit=1)[0])
        assert path == f"repos/{REPO}/actions/runs/{run_id}/jobs?filter=all&per_page=100"
        return {
            "jobs": [_job("success", "2026-12-21T22:50:00Z", "2026-12-21T22:50:20Z", name="e2e scope")]
            + jobs_by_run[run_id]
        }

    return api


def _skip(jobs_by_run: dict[int, list[dict]], event: admission.RunEvent = HOURLY_RUN) -> tuple[str, list[str]]:
    calls: list[str] = []
    admitted = admission.resolve_admission(event, _api(jobs_by_run, calls))
    assert admitted == admission.Admission("schedule", "", False, "", admitted.skip)
    return admitted.skip, calls


@pytest.mark.parametrize(
    "gate",
    [
        AT_THE_LIMIT,
        _job("failure", "2026-12-21T22:50:52Z", "2026-12-21T22:51:00Z"),
        _job("success", "2026-12-21T22:50:52Z", "2026-12-21T23:10:00Z"),
        _job("timed_out", "2026-12-21T22:50:52Z", "2026-12-21T23:31:15Z"),
    ],
    ids=["cut at its limit", "red", "green", "timed out"],
)
def test_an_hourly_run_skips_a_commit_a_scheduled_gate_finished_on(gate: dict) -> None:
    """[if] an hourly run re-tests a commit a scheduled gate finished on [then] seats burn, [else stop]."""
    skip, calls = _skip({3: [SKIPPED], 2: [gate, ROOT_RED], 1: [gate, ROOT_RED]})
    assert "already finished on 744dcfc749" in skip and "https://github.com/r/2" in skip
    assert len(calls) == 3, "newest first, and the walk stops at the finished gate"


@pytest.mark.parametrize("root, result", [(ROOT_RED, "failure"), (ROOT_RED | {"conclusion": "success"}, "success")])
def test_a_skipped_hourly_run_names_the_result_it_stands_on(root: dict, result: str) -> None:
    """[if] a green skipped run hides that its commit last tested red [then] it reads as a recovery, [else stop]."""
    green = _job("success", "2026-12-21T22:50:52Z", "2026-12-21T23:10:00Z")
    assert f"with result {result}: https://github.com/r/2" in _skip({3: [SKIPPED], 2: [green, root]})[0]


# ----- the diff since the last finished gate (ADR-NEW-e2e-hourly-tests-the-diff) -----


def _base(jobs_by_run: dict[int, list[dict]], shas: dict[int, str], event: admission.RunEvent = HOURLY_RUN) -> str:
    admitted = admission.resolve_admission(event, _api(jobs_by_run, [], shas))
    assert admitted.skip == "" and admitted.outputs()["diff_base"] == admitted.diff_base
    return admitted.diff_base


def test_a_new_commit_is_diffed_against_the_newest_finished_gate() -> None:
    """[if] the base is a run that tested nothing [then] its change is never tested, [else stop]."""
    done, oldest = [AT_THE_LIMIT, ROOT_RED], "3c32cbb4935e0d1f7a86b24c9d5e3f10a7b8c6d2"
    assert _base({2: done, 1: done}, {2: OLDER, 1: oldest}) == OLDER
    assert _base({3: [SKIPPED], 2: done}, {3: oldest, 2: OLDER}) == OLDER
    assert _base({3: [CUT_SHORT, ROOT_RED], 2: done}, {3: oldest, 2: OLDER}) == OLDER


def test_no_finished_gate_leaves_the_hourly_a_full_run() -> None:
    """[if] an hourly run invents a base [then] untested changes pass as covered, [else stop]."""
    assert _base({}, {}) == ""
    assert _base({1: [SKIPPED]}, {1: OLDER}) == ""


def test_only_the_hourly_is_narrowed() -> None:
    """[if] the nightly is narrowed [then] no run measures every spec and the map goes stale, [else stop]."""
    done = {1: [AT_THE_LIMIT, ROOT_RED]}
    assert _base(done, {1: OLDER}, replace(HOURLY_RUN, schedule=NIGHTLY_CRON)) == ""
    for event_name in ("push", "workflow_dispatch"):
        assert _base(done, {1: OLDER}, replace(HOURLY_RUN, event_name=event_name, schedule="")) == ""


def test_the_workflow_hands_the_base_to_the_scope_decision() -> None:
    """[if] the scope step loses the base [then] every hourly runs the full gate again, [else stop]."""
    scope = _workflow()["jobs"]["scope"]
    (decide,) = [step for step in scope["steps"] if step.get("id") == "decide"]
    assert decide["env"][DIFF_BASE_ENV] == "${{ steps.pr.outputs.diff_base }}"


@pytest.mark.parametrize(
    "jobs",
    [
        {},
        {1: []},
        {1: [SKIPPED, ROOT_RED]},
        {1: [CUT_SHORT, ROOT_RED]},
        {1: [_job(None, "2026-12-21T22:50:52Z", "", status="in_progress"), ROOT_RED]},
        {1: [AT_THE_LIMIT | {"name": "e2e extended (nightly)"}, ROOT_RED]},
        {1: [AT_THE_LIMIT]},
        {1: [AT_THE_LIMIT, AT_THE_LIMIT | {"name": ROOT}]},
        {2: [ROOT_RED], 1: [AT_THE_LIMIT]},
    ],
    ids=[
        "first run",
        "no gate job",
        "gate skipped",
        "cancelled early",
        "still running",
        "another job",
        "root suite missing",
        "root suite cancelled before its own 60 min limit",
        "halves of two runs",
    ],
)
def test_an_hourly_run_tests_a_commit_no_scheduled_gate_finished_on(jobs: dict[int, list[dict]]) -> None:
    """[if] a run that never ran the gate counts as finished [then] a commit goes untested, [else stop]."""
    assert _skip(jobs)[0] == ""


def test_only_the_hourly_cron_reads_or_takes_the_skip() -> None:
    """[if] a nightly, push or dispatch run takes the skip [then] a forced re-run is refused, [else stop]."""
    skip, calls = _skip({1: [AT_THE_LIMIT, ROOT_RED]}, replace(HOURLY_RUN, schedule=NIGHTLY_CRON))
    assert (skip, calls) == ("", [])
    for event_name in ("push", "workflow_dispatch"):
        calls = []
        event = replace(HOURLY_RUN, event_name=event_name, schedule="")
        assert admission.resolve_admission(event, _api({1: [AT_THE_LIMIT, ROOT_RED]}, calls)).skip == ""
        assert calls == []


def test_the_skip_matches_the_workflow_it_reads() -> None:
    """[if] the cron, gate name or limit drifts from e2e.yml [then] the skip never fires, [else stop]."""
    jobs = _workflow()["jobs"]
    assert admission.HOURLY_CRON == HOURLY_CRON
    assert {jobs[j]["name"]: jobs[j]["timeout-minutes"] for j in ("gate", "root")} == admission.GATE_JOBS
    (resolve,) = [step for step in jobs["scope"]["steps"] if step.get("id") == "pr"]
    assert resolve["env"]["SCHEDULE"] == "${{ github.event.schedule }}"
    assert _workflow()["permissions"]["actions"] == "read"


def test_a_skipped_hour_reports_no_verdict() -> None:
    """[if] a skipped hour runs the verdict job [then] a red commit shows a green verdict, [else stop]."""
    condition = " ".join(str(_workflow()["jobs"]["verdict"]["if"]).split())
    assert condition.endswith("&& !(github.event_name == 'schedule' && needs.scope.outputs.in_scope == 'false') }}")
