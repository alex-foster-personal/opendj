"""The `frontend unit + check + build` job's deadline holds on a loaded runner (DEVOPS-15911).

On loaded agentbox-N runners (1.7 to 2.9 load per CPU, Tue 17 Nov 2026) the unit step
alone took 20.1 to 22.6 min and the job was cancelled at its 25-minute limit with every
test passing. The deadline is now 40 min. Raising it must not buy the time by running
less: every check the job ran before still runs in it, with the same per-test timeout
and the same bounded worker count.

- [if] the frontend job's timeout-minutes drops below 40 [then] a loaded runner cancels a green run again, [else stop].
- [if] the frontend job's timeout-minutes rises above 45 [then] a hung job holds a heavy runner slot longer than measured need, [else stop].
- [if] the unit, svelte-check or Electron step leaves the job, or gains an `if:` that skips it [then] the deadline was bought by checking less, [else stop].
- [if] `pnpm test:unit` loses `--test-timeout=180000` [then] a hung test waits for the job deadline instead of failing, [else stop].

Main's bundle measurement (same requirement): a pull request with no published
`bundle-measure-<merge parent>` builds main's base tree in-run, about 12 min on a loaded
runner. The `frontend` job published it only after its unit tests, so a cancelled or red
main push published nothing (99cf1f48, Tue 17 Nov 2026). `frontend-build` now measures and
publishes it right after the build, independent of any test.

- [if] `frontend-build` stops measuring or publishing `bundle-measure-<sha>` on a main push [then] PRs on a cancelled main commit pay a base build again, [else stop].
- [if] the publish name differs from the key the pull request fetch reads [then] nothing ever finds it, [else stop].
- [if] the measure step can fail `frontend-build` [then] a coverage miss skips main's unit tests, [else stop].
- [if] a reused build reaches the measure step with no node, pnpm install or route dictionary [then] it measures nothing, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.requirement("DEVOPS-15911")

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PACKAGE_JSON = REPO_ROOT / "apps" / "webui" / "frontend" / "package.json"

#: Worst measured total, 26.5 min at 2.2 load per CPU, scaled to 3.0 per CPU is about 35 min.
FLOOR_MINUTES = 40
#: The ceiling keeps a hung job from holding a heavy-pool slot far past measured need.
CEILING_MINUTES = 45

#: (step name, the command it must still run): the checks the job ran before this change.
KEPT_STEPS = (
    ("Run frontend unit tests", "pnpm test:unit"),
    ("Run Svelte checks", "pnpm check"),
    ("Electron desktop shell unit tests", "pnpm test"),
)


def _frontend_job() -> dict:
    return yaml.safe_load(CI_YML.read_text(encoding="utf-8"))["jobs"]["frontend"]


def test_frontend_job_deadline_covers_a_loaded_runner() -> None:
    """[if] timeout-minutes is under 40 or over 45 [then] fail, [else stop]."""
    job = _frontend_job()
    assert job["name"] == "frontend unit + check + build"
    assert FLOOR_MINUTES <= job["timeout-minutes"] <= CEILING_MINUTES, job["timeout-minutes"]


@pytest.mark.parametrize(("name", "command"), KEPT_STEPS)
def test_every_check_still_runs_in_the_job(name: str, command: str) -> None:
    """[if] a kept step is gone, changed or conditional [then] fail, [else stop]."""
    steps = {s.get("name"): s for s in _frontend_job()["steps"]}
    assert name in steps, f"{name} left the frontend job"
    step = steps[name]
    assert command in step["run"], step["run"]
    assert "if" not in step, f"{name} gained an if: {step.get('if')}"
    assert "continue-on-error" not in step, f"{name} became non-fatal"


def test_unit_tests_keep_their_per_test_timeout_and_workers() -> None:
    """[if] test:unit loses its per-test timeout or its bounded concurrency [then] fail, [else stop]."""
    script = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))["scripts"]["test:unit"]
    assert "--test-timeout=180000" in script
    assert "--test-concurrency=4" in script


MAIN_PUSH = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
REUSED = "steps.tree-cache.outputs.cache-hit == 'true' && steps.reuse.outcome != 'failure'"


def _steps(job_id: str) -> dict[str, dict]:
    job = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))["jobs"][job_id]
    return {s.get("name"): s for s in job["steps"]}


def test_frontend_build_measures_and_publishes_main_after_the_build() -> None:
    """[if] main's measurement leaves frontend-build or waits on tests [then] fail, [else stop]."""
    steps = _steps("frontend-build")
    names = list(steps)
    measure = steps["Bundle budgets - measure main for later PRs"]
    publish = steps["Bundle budgets - publish main's measurement for later PRs (from the build)"]
    assert names.index("Build production frontend") < names.index("Bundle budgets - measure main for later PRs")
    assert names.index("Bundle budgets - measure main for later PRs") < names.index(
        "Bundle budgets - publish main's measurement for later PRs (from the build)"
    )
    assert measure["if"] == MAIN_PUSH
    assert measure["continue-on-error"] is True
    assert "--report-only" in measure["run"] and "check-bundle-size.sh" in measure["run"]
    assert "svelte-kit sync" in measure["run"]
    assert publish["if"] == f"{MAIN_PUSH} && steps.bundle-measure-main.outcome == 'success'"
    assert publish["uses"] == "./.github/actions/r2-artifact"
    assert publish["with"]["mode"] == "upload" and publish["with"]["shared"] == "true"
    assert publish["with"]["path"] == "${{ runner.temp }}/bundle-measure-main/bundle-measure.json"
    assert '"$out/bundle-measure.json"' in measure["run"] and "bundle-measure-main" in measure["run"]


def test_published_name_is_the_key_pull_requests_fetch() -> None:
    """[if] the publish name and the PR fetch key drift apart [then] fail, [else stop]."""
    publish = _steps("frontend-build")["Bundle budgets - publish main's measurement for later PRs (from the build)"]
    fetch = _steps("frontend")["Bundle budgets - fetch main's measurement at the merge base"]
    assert publish["with"]["name"] == "bundle-measure-${{ github.sha }}"
    assert fetch["with"]["name"] == "bundle-measure-${{ steps.bundle-base.outputs.sha }}"
    assert publish["with"]["name"].split("${{")[0] == fetch["with"]["name"].split("${{")[0]


@pytest.mark.parametrize(
    "name",
    [
        "Enable pinned pnpm for main's bundle measurement (reused build)",
        "Setup Node for main's bundle measurement (reused build)",
        "Install frontend dependencies for main's bundle measurement (reused build)",
    ],
)
def test_a_reused_build_gets_node_and_dependencies_before_the_measure(name: str) -> None:
    """[if] a reused build skips node or the install before measuring [then] fail, [else stop]."""
    steps = _steps("frontend-build")
    names = list(steps)
    assert steps[name]["if"] == f"{MAIN_PUSH} && {REUSED}"
    assert names.index(name) < names.index("Bundle budgets - measure main for later PRs")
