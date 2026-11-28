"""ci.yml's `Run frontend unit tests` step: selected on a pull request, the whole suite elsewhere.

The step's own shell runs here against a stand-in `pnpm` that records its arguments, so each
branch is judged by what it would run (issue #10882).

Regression lines:
  - [if] a push, schedule or dispatch runs anything but the whole suite [then] fail, [else stop].
  - [if] a pull request with a selection runs more than it [then] fail, [else stop].
  - [if] a failed selector, or an empty or missing list, runs less than the whole suite [then] fail, [else stop].
  - [if] a whole-suite fallback does not say why in the log [then] fail, [else stop].
  - [if] `test:unit:files` and `test:unit` stop sharing their flags [then] fail, [else stop].
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.requirement("CIBUDGET-16921")

REPO = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")


def _steps() -> dict[str, dict]:
    job = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]["frontend"]
    return {s.get("name"): s for s in job["steps"]}


def _run(tmp_path: Path, *, event: str, outcome: str, mode: str, listed: str | None) -> tuple[list[str], str]:
    """(pnpm arguments, log) of the step's shell under one combination of selector results."""
    assert BASH, "the step is a bash script; install bash to check it"
    record = tmp_path / "pnpm.txt"
    pnpm = tmp_path / "pnpm"
    pnpm.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RECORD"\n')
    pnpm.chmod(0o755)
    if listed is not None:
        (tmp_path / "frontend-unit-tests.txt").write_text(listed)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "RECORD": str(record),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_EVENT_NAME": event,
        "SELECT_OUTCOME": outcome,
        "SELECT_MODE": mode,
    }
    script = _steps()["Run frontend unit tests"]["run"]
    done = subprocess.run([BASH, "-c", script], env=env, capture_output=True, text=True, check=True)
    return record.read_text().splitlines(), done.stdout


def test_a_pull_request_runs_exactly_the_selected_files(tmp_path: Path) -> None:
    listed = "tests/unit/a.test.mjs\ntests/unit/b.test.mjs\n"
    args, log = _run(tmp_path, event="pull_request", outcome="success", mode="selected", listed=listed)
    assert args == ["test:unit:files", "tests/unit/a.test.mjs", "tests/unit/b.test.mjs"]
    assert "running 2 selected test files" in log


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_every_other_event_runs_the_whole_suite(tmp_path: Path, event: str) -> None:
    args, log = _run(tmp_path, event=event, outcome="skipped", mode="", listed=None)
    assert args == ["test:unit"]
    assert f"event={event}" in log
    # Even a stray selection on the runner does not narrow it.
    args, _ = _run(tmp_path, event=event, outcome="success", mode="selected", listed="tests/unit/a.test.mjs\n")
    assert args == ["test:unit"]


@pytest.mark.parametrize(
    ("outcome", "mode", "listed"),
    [
        ("failure", "", None),
        ("failure", "selected", "tests/unit/a.test.mjs\n"),
        ("cancelled", "", None),
        ("success", "selected", ""),
        ("success", "selected", None),
        ("success", "", "tests/unit/a.test.mjs\n"),
    ],
)
def test_an_unusable_selection_runs_the_whole_suite_and_says_why(
    tmp_path: Path, outcome: str, mode: str, listed: str | None
) -> None:
    args, log = _run(tmp_path, event="pull_request", outcome=outcome, mode=mode, listed=listed)
    assert args == ["test:unit"]
    assert "::warning" in log and f"outcome={outcome}" in log


def test_a_selector_answer_of_all_runs_the_whole_suite(tmp_path: Path) -> None:
    args, log = _run(tmp_path, event="pull_request", outcome="success", mode="all", listed="tests/unit/a.test.mjs\n")
    assert args == ["test:unit"]
    assert "::warning" not in log and "mode=all" in log


def test_the_select_step_runs_first_on_pull_requests_only_and_never_fails_the_job() -> None:
    steps = _steps()
    names = list(steps)
    select = steps["Select frontend unit tests (pull request)"]
    assert names.index("Select frontend unit tests (pull request)") < names.index("Run frontend unit tests")
    assert select["if"] == "github.event_name == 'pull_request'"
    assert select["continue-on-error"] is True
    assert select["env"]["PR_BODY"] == "${{ github.event.pull_request.body }}"
    assert "scripts.ci_frontend_unit_selection --changed-from-merge-commit" in select["run"]
    run = steps["Run frontend unit tests"]
    assert run["env"]["SELECT_MODE"] == "${{ steps.frontend_unit_select.outputs.mode }}"
    assert run["env"]["SELECT_OUTCOME"] == "${{ steps.frontend_unit_select.outcome }}"


def test_the_selected_run_uses_the_whole_suite_flags() -> None:
    scripts = json.loads((REPO / "apps/webui/frontend/package.json").read_text(encoding="utf-8"))["scripts"]
    assert scripts["test:unit"] == f"{scripts['test:unit:files']} tests/unit/*.test.mjs"
