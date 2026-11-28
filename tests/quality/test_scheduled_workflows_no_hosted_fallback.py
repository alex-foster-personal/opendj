"""Scheduled and bookkeeping workflows fail closed when CI_RUNS_ON_LINUX is empty (#11342).

Audit #4264 F2: with a `|| '"ubuntu-latest"'` fallback, emptying the runner
variable silently moved every scheduled job to GitHub-hosted runners, too cheap
per run for the per-run cost guard to notice.

Regression lines:
  - if any job in these four workflows still falls back to ubuntu-latest then broken
  - if any job in these four workflows stops reading a vars.CI_RUNS_ON_* runner then broken

-Claude
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
SCHEDULED = ("ci-budget-watch.yml", "main-control.yml", "periodic-checks.yml", "full-ci.yml")


def _runs_on_by_job(name: str) -> dict[str, str]:
    path = WORKFLOWS / name
    assert path.is_file(), f"workflow is missing: {path}"
    jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    return {job_id: str(job["runs-on"]) for job_id, job in jobs.items() if "runs-on" in job}


@pytest.mark.parametrize("name", SCHEDULED)
def test_no_job_falls_back_to_a_hosted_runner(name: str) -> None:
    runs_on = _runs_on_by_job(name)
    assert runs_on, f"{name} has no job with runs-on"
    hosted = {job: expr for job, expr in runs_on.items() if "ubuntu-latest" in expr}
    assert not hosted, f"{name} jobs fall back to GitHub-hosted runners: {hosted}"


@pytest.mark.parametrize("name", SCHEDULED)
def test_every_job_reads_a_self_hosted_runner_var(name: str) -> None:
    unpinned = {job: expr for job, expr in _runs_on_by_job(name).items() if "vars.CI_RUNS_ON_" not in expr}
    assert not unpinned, f"{name} jobs not on a vars.CI_RUNS_ON_* runner: {unpinned}"
