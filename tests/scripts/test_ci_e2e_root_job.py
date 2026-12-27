"""The root Playwright suite has a job, a time limit and a runner route of its own (issue #17178).

Inside the `gate` job it got what the named gates left of 40 minutes and never finished.

Regression lines:
  - [if] the root suite moves back behind the named gates [then] it stops half way again, [else stop].
  - [if] its deadline and its job limit disagree [then] GitHub cuts it before the verdict, [else stop].
  - [if] its deadline kills it before it reports [then] a cut run explains nothing, [else stop].
  - [if] it loses its runner preference [then] agentbox3 carries it again, [else stop].
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests.scripts.ci_runner_routes import E2E_GATE_RUNS_ON, E2E_ROOT_DISJUNCT, E2E_ROOT_RUNS_ON

REPO = Path(__file__).resolve().parents[2]
E2E = REPO / ".github" / "workflows" / "e2e.yml"

pytestmark = pytest.mark.requirement("DEVOPS-17312")


def _jobs() -> dict:
    return yaml.safe_load(E2E.read_text(encoding="utf-8"))["jobs"]


def _suites(job: dict) -> list[str]:
    runs = [step for step in job["steps"] if re.search(r"playwright test|test:e2e", step.get("run", ""))]
    return [step.get("id") or step["name"] for step in runs]


def test_the_root_suite_is_the_only_suite_in_its_job() -> None:
    """[if] another suite shares the root job [then] its time comes out of the root suite's, [else stop]."""
    jobs = _jobs()
    assert _suites(jobs["root"]) == ["root-playwright"]
    assert "root-playwright" not in _suites(jobs["gate"]) and len(_suites(jobs["gate"])) > 5


def test_the_deadline_counts_from_the_jobs_own_limit() -> None:
    """[if] the suite's deadline is not its job's limit less the reserve [then] it is cut, [else stop]."""
    root = _jobs()["root"]
    (suite,) = [step for step in root["steps"] if step.get("id") == "root-playwright"]
    assert f"JOB_STARTED + {root['timeout-minutes']} * 60 - ROOT_DEADLINE_RESERVE_S" in suite["run"]
    assert root["steps"][0]["id"] == "job-clock"


def test_a_suite_cut_at_its_deadline_still_reports_its_failures() -> None:
    """[if] the deadline kills Playwright before it reports [then] a cut run explains nothing, [else stop]."""
    (suite,) = [step for step in _jobs()["root"]["steps"] if step.get("id") == "root-playwright"]
    stop = re.search(r"timeout --signal=INT --kill-after=(\d+) \"\$\{budget\}\"", suite["run"])
    assert stop, "SIGTERM, timeout's default, ends Playwright with no failure list and no JUnit file"
    # The grace period comes out of the reserve, which must still leave time for the verdict and map.
    assert int(stop[1]) * 2 <= int(suite["env"]["ROOT_DEADLINE_RESERVE_S"])


def test_the_root_job_runs_the_gates_own_setup() -> None:
    """[if] the two jobs' setup differs [then] the suite runs in an environment no gate has, [else stop]."""
    jobs = _jobs()
    gate, root = jobs["gate"]["steps"], jobs["root"]["steps"]
    setup = root[: next(i for i, step in enumerate(root) if step.get("id") == "root-playwright")]
    assert len(setup) == 23 and setup == gate[:23]
    assert gate[23]["id"] == "frontend-artifact", "the one setup step the Vite-served suite does not need"
    assert jobs["root"]["env"] == jobs["gate"]["env"]


def test_the_root_job_prefers_its_own_runners_then_takes_the_gates_route() -> None:
    """[if] the preference is lost or the fallback differs [then] unset changes the routing, [else stop]."""
    jobs = _jobs()
    assert jobs["root"]["runs-on"] == E2E_ROOT_RUNS_ON
    assert E2E_ROOT_RUNS_ON.replace(f"{E2E_ROOT_DISJUNCT} || ", "", 1) == E2E_GATE_RUNS_ON
    assert [name for name, job in jobs.items() if "CI_RUNS_ON_E2E_ROOT" in str(job["runs-on"])] == ["root"]


def test_the_two_jobs_failure_artifacts_have_different_names() -> None:
    """[if] both jobs upload one name [then] the later one replaces the other's traces, [else stop]."""
    names = [
        step["with"]["name"]
        for job in ("gate", "root")
        for step in _jobs()[job]["steps"]
        if "r2-artifact" in step.get("uses", "") and step.get("if") == "failure()"
    ]
    assert names == ["e2e-gate-failures", "e2e-root-failures"]
