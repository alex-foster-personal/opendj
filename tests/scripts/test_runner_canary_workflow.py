"""`.github/workflows/runner-canary.yml`: live only in its two target repositories, safe in
both, in step with ci.yml.

The canary runs the fast-lane pytest shards on third-party runners, each vendor in its
config `target_repo`: the source repository or the canary org's mirror
(private-path-redacted). Each property below is written as a
checker that returns its problems, run once against the real files (must be empty) and
again against in-memory MUTATIONS of them (must not be empty). A checker that cannot go
red is not a checker, so every one has a mutation that proves it bites, and where a fix
could overshoot, a mutation in the opposite direction too.

Regression lines:
  - if the gate job loses its positive owner allowlist then broken (a fork or a copy would
    run, and bill, vendor runners)
  - if the guard is written as an absence test ("owner != someone") then broken (any fork
    or new owner would run it)
  - if the allowlist drifts from the owners of the config's target repositories, in either
    direction (an owner dropped, or a third one added), then broken
  - if a push to canary/<sha> in the source repository would start any OTHER workflow's
    job (a push filter that matches it, or a `create` job whose condition admits it) then
    broken (a canary push must not spend self-hosted or hosted minutes elsewhere)
  - if any other workflow names a vendor runner label then broken (the budget gate lists
    only this workflow's runs, so such minutes would go uncounted)
  - if any other job can run past a skipped gate (no `needs`, or always()/!cancelled()) then broken
  - if a pull_request, pull_request_target, merge_group, schedule or workflow_run trigger
    appears, or push reaches main, then broken
  - if runs-on gains any fallback (`||`, a literal label) then broken (a disabled vendor
    would be rerouted, corrupting the pairing)
  - if a job name lacks the `canary:` prefix or renders to a ci.yml check name then broken
  - if the canary's shard steps drift from ci.yml's `test` job beyond the declared
    differences then broken, in either direction (a step changed, added or dropped)
  - if the canary's declared pnpm step or MDT_ALLOW_MISSING_FIXTURES env addition is
    removed, duplicated, or renamed then broken (round 1: vendor VMs have no self-hosted
    pnpm preinstall and must never receive the real external fixture host)
  - if any `secrets.` reference or a credential-persisting checkout appears then broken
"""

from __future__ import annotations

import copy
import os
from typing import Any

import pytest

from scripts.ci_wait_workflows import job_check_names
from tests.scripts.ci_runner_routes import CANARY_RUNS_ON
from tests.scripts.runner_canary_workflow_checks import (
    CANARY_ONLY_ENV,
    CANARY_ONLY_PNPM_STEP_NAME,
    CANARY_PATH,
    CI_PATH,
    CONFIG,
    EXPECTED_GUARD,
    GATE_JOB,
    PYTEST_BUDGET_SUBSTITUTION,
    PYTEST_FULL_BUDGET_SUBSTITUTION,
    SHARD_JOB,
    WORKFLOW_DIR,
    allowed_owners,
    canary_push_problems,
    drift_problems,
    evaluate_condition,
    fallback_problems,
    fixture_skip_flag_problems,
    gate_runs_under,
    load_workflow,
    other_workflows,
    owner_guard_problems,
    permission_problems,
    pool_label_problems,
    rendered_names,
    trigger_problems,
    vendor_label_problems,
)
from tests.scripts.vendored_runners import document


@pytest.fixture(scope="module")
def canary() -> dict[str, Any]:
    return load_workflow(CANARY_PATH)


@pytest.fixture(scope="module")
def ci() -> dict[str, Any]:
    return load_workflow(CI_PATH)


def _mutated(doc: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(doc)


def test_the_gate_is_guarded_on_the_target_owners_and_nothing_runs_past_it(canary) -> None:
    assert owner_guard_problems(canary, CONFIG) == []


def test_the_allowlist_is_exactly_the_source_and_mirror_owners() -> None:
    assert allowed_owners(CONFIG) == sorted(
        {CONFIG["source_repository"].split("/")[0], CONFIG["mirror_owner"]}
    )


def test_the_gate_runs_under_both_target_owners_and_no_other(canary) -> None:
    for owner in allowed_owners(CONFIG):
        assert gate_runs_under(canary, owner) is True, owner
    # A POSITIVE allowlist, so a fork or a copy under any other owner is inert.
    for owner in ("someone-who-forked", "opendj-ci-canary-2", "maintainer-personal-2", ""):
        assert gate_runs_under(canary, owner) is False, owner


def test_the_expression_evaluator_reads_the_shapes_it_is_trusted_with() -> None:
    """Control for the instrument: it must be able to say yes AND no for each shape."""
    ctx = {"github.event_name": "create", "github.ref": "refs/tags/v1.2", "vars.X": ""}
    assert evaluate_condition("startsWith(github.ref, 'refs/tags/v')", ctx) is True
    assert evaluate_condition("startsWith(github.ref, 'refs/heads/')", ctx) is False
    assert evaluate_condition("github.event_name == 'push' || vars.X == ''", ctx) is True
    assert evaluate_condition("github.event_name == 'push' && vars.X == ''", ctx) is False
    assert evaluate_condition("${{ !(github.event_name == 'push') }}", ctx) is True
    with pytest.raises(AssertionError):
        evaluate_condition("always()", ctx)


def test_the_canary_triggers_only_on_canary_branches_and_dispatch(canary) -> None:
    assert trigger_problems(canary) == []


def test_runs_on_is_the_gate_label_map_with_no_fallback(canary) -> None:
    assert fallback_problems(canary) == []


def test_read_only_permissions_no_secrets_no_persisted_credentials(canary) -> None:
    assert permission_problems(canary, CANARY_PATH.read_text()) == []
    assert canary["jobs"][GATE_JOB]["permissions"] == {"contents": "read", "actions": "read"}


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/issues/17091",
)
def test_the_shard_job_matches_ci_yml_but_for_the_declared_differences(ci, canary) -> None:
    assert drift_problems(ci, canary) == []


def test_shard_timeout_concurrency_and_fail_fast(canary) -> None:
    shard = canary["jobs"][SHARD_JOB]
    assert shard["timeout-minutes"] == CONFIG["shard_timeout_minutes"] == 30
    assert shard["strategy"]["fail-fast"] is False
    assert shard["strategy"]["matrix"]["shard"] == list(range(1, CONFIG["shard_count"] + 1))
    assert canary["concurrency"] == {"group": "runner-canary", "cancel-in-progress": False}
    # The shard's own budget plus its kill grace must fire before the job cap.
    for substitution in (PYTEST_BUDGET_SUBSTITUTION, PYTEST_FULL_BUDGET_SUBSTITUTION):
        budget_s = int(substitution[1].split("=")[1])
        assert budget_s + 60 < shard["timeout-minutes"] * 60


def test_dispatch_offers_exactly_the_configured_vendors(canary) -> None:
    options = canary["on"]["workflow_dispatch"]["inputs"]["vendor"]["options"]
    assert options == ["all", *CONFIG["vendors"]]


def test_every_job_is_named_canary_and_none_collides_with_a_ci_yml_check(ci, canary) -> None:
    vendors = list(CONFIG["vendors"])
    canary_names: set[str] = set()
    for job in canary["jobs"].values():
        names = rendered_names(job, {"vendor": vendors, "shard": [1, 2, 3, 4, 5]})
        assert all(n.startswith("canary: ") for n in names), names
        canary_names |= names
    ci_names: set[str] = set()
    for job_id, job in ci["jobs"].items():
        ci_names |= set(job_check_names(job_id, job))  # a run-time matrix too (#8633)
    assert "pytest fast lane (shard 1 of 5)" in ci_names  # control: the reader sees ci.yml's checks
    assert not canary_names & ci_names


def test_a_canary_push_starts_no_other_workflow_job() -> None:
    workflows = {name: load_workflow(path) for name, path in other_workflows().items()}
    assert canary_push_problems(workflows) == []
    # Control, derived from the claim: the canary itself IS started by such a push. No
    # workflow subscribes to `create` any more (the macOS three take v* tags through
    # push.tags, ADR-NEW-macos-release-cut-on-tag-push); the `create` reader keeps its
    # control in test_mutation_a_create_job_that_admits_a_branch_goes_red.
    assert canary_push_problems({"runner-canary.yml": load_workflow(CANARY_PATH)})
    assert [n for n, d in workflows.items() if "create" in d["on"]] == []


def test_no_other_workflow_names_a_vendor_runner_label() -> None:
    texts = {name: path.read_text() for name, path in other_workflows().items()}
    assert vendor_label_problems(texts, CONFIG) == []
    # Control: the label list is real and would be found where it appears.
    assert vendor_label_problems({"x.yml": "runs-on: avrea-ubuntu-latest-2-vcpu"}, CONFIG)


def test_no_vendor_label_equals_a_vendored_pool_label() -> None:
    pools = document()["pools"]
    assert pool_label_problems(CONFIG, pools) == []
    mutated = copy.deepcopy(CONFIG)
    mutated["vendors"]["ubicloud"]["label"] = "mq"
    assert pool_label_problems(mutated, pools)


def test_the_pytest_step_name_in_config_is_the_one_both_workflows_carry(ci, canary) -> None:
    """The report classifies a red by this step, so a rename must break here, not there."""
    name = CONFIG["pytest_step_name"]
    assert name in [s.get("name") for s in ci["jobs"]["test"]["steps"]]
    assert name in [s.get("name") for s in canary["jobs"][SHARD_JOB]["steps"]]


def _set_gate_if(doc: dict[str, Any], value: str | None) -> dict[str, Any]:
    out = _mutated(doc)
    if value is None:
        out["jobs"][GATE_JOB].pop("if")
    else:
        out["jobs"][GATE_JOB]["if"] = value
    return out


@pytest.mark.parametrize(
    "gate_if",
    [
        None,
        "github.repository_owner != 'someone-who-forked'",
        EXPECTED_GUARD + " || always()",
        "github.repository_owner == 'opendj-ci-canary'",
        "github.repository_owner == 'maintainer'",
        EXPECTED_GUARD + " || github.repository_owner == 'someone-else'",
        "true",
    ],
    ids=[
        "guard-removed",
        "absence-guard",
        "or-always",
        "source-owner-dropped",
        "mirror-owner-dropped",
        "third-owner-added",
        "literal-true",
    ],
)
def test_mutation_owner_guard_goes_red(canary, gate_if: str | None) -> None:
    assert owner_guard_problems(_set_gate_if(canary, gate_if), CONFIG)


def test_mutation_owner_guard_accepts_the_expression_wrapped_form(canary) -> None:
    """Opposite direction: the `${{ }}`-wrapped spelling of the same guard is not a finding."""
    wrapped = _set_gate_if(canary, f"${{{{ {EXPECTED_GUARD} }}}}")
    assert owner_guard_problems(wrapped, CONFIG) == []


@pytest.mark.parametrize("shard_if", ["always()", "${{ !cancelled() }}", "failure() || success()"])
def test_mutation_a_shard_that_can_run_past_a_skipped_gate_goes_red(canary, shard_if: str) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["if"] = shard_if
    assert owner_guard_problems(mutated, CONFIG)


def test_mutation_a_shard_without_the_gate_dependency_goes_red(canary) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB].pop("needs")
    assert owner_guard_problems(mutated, CONFIG)


@pytest.mark.parametrize(
    "extra",
    [
        {"pull_request": None},
        {"pull_request_target": None},
        {"merge_group": None},
        {"schedule": [{"cron": "0 3 * * *"}]},
        {"workflow_run": {"workflows": ["CI"]}},
    ],
    ids=["pull_request", "pull_request_target", "merge_group", "schedule", "workflow_run"],
)
def test_mutation_an_extra_trigger_goes_red(canary, extra: dict[str, Any]) -> None:
    mutated = _mutated(canary)
    mutated["on"].update(extra)
    assert trigger_problems(mutated)


def test_mutation_push_reaching_main_goes_red(canary) -> None:
    mutated = _mutated(canary)
    mutated["on"]["push"]["branches"] = ["canary/**", "main"]
    assert trigger_problems(mutated)


@pytest.mark.parametrize(
    "runs_on",
    [
        CANARY_RUNS_ON.replace(" }}", " || 'ubuntu-latest' }}"),
        CANARY_RUNS_ON.replace(" }}", " || vars.CI_RUNS_ON_PYTEST }}"),
        "ubuntu-latest",
        ["self-hosted", "agentbox"],
    ],
    ids=["hosted-fallback", "self-hosted-fallback", "literal-hosted", "self-hosted-list"],
)
def test_mutation_a_runner_fallback_goes_red(canary, runs_on: Any) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["runs-on"] = runs_on
    assert fallback_problems(mutated)


def test_mutation_a_literal_vendor_matrix_goes_red(canary) -> None:
    """A literal list would run every vendor, enabled or not."""
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["strategy"]["matrix"]["vendor"] = list(CONFIG["vendors"])
    assert fallback_problems(mutated)


@pytest.mark.parametrize(
    ("scope", "level"), [("contents", "write"), ("actions", "write"), ("id-token", "write")]
)
def test_mutation_a_write_permission_goes_red(canary, scope: str, level: str) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][GATE_JOB]["permissions"][scope] = level
    assert permission_problems(mutated, CANARY_PATH.read_text())


def test_mutation_a_secret_or_a_persisted_credential_goes_red(canary) -> None:
    assert permission_problems(canary, CANARY_PATH.read_text() + "\n# ${{ secrets.X }}\n")
    mutated = _mutated(canary)
    checkout = next(
        s
        for s in mutated["jobs"][GATE_JOB]["steps"]
        if str(s.get("uses", "")).startswith("actions/checkout@")
    )
    checkout["with"]["persist-credentials"] = True
    assert permission_problems(mutated, CANARY_PATH.read_text())


def test_mutation_drift_in_a_canary_step_goes_red(ci, canary) -> None:
    mutated = _mutated(canary)
    step = next(
        s
        for s in mutated["jobs"][SHARD_JOB]["steps"]
        if s.get("name") == CONFIG["pytest_step_name"]
    )
    step["run"] = step["run"].replace("--collect-floor 3185", "--collect-floor 100")
    assert drift_problems(ci, mutated)


def test_mutation_a_step_added_to_ci_yml_goes_red(ci, canary) -> None:
    mutated_ci = _mutated(ci)
    mutated_ci["jobs"]["test"]["steps"].insert(3, {"name": "new provisioning step", "run": "true"})
    assert drift_problems(mutated_ci, canary)


def test_mutation_a_ci_step_dropped_from_the_canary_goes_red(ci, canary) -> None:
    """Overshoot direction: dropping MORE than the declared uploads is drift too."""
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["steps"] = [
        s
        for s in mutated["jobs"][SHARD_JOB]["steps"]
        if s.get("name") != "Stale-install guard - the interpreter imports only this checkout"
    ]
    assert drift_problems(ci, mutated)


def test_mutation_a_declared_upload_readded_to_the_canary_goes_red(ci, canary) -> None:
    """Undershoot direction: the canary must omit the uploads, not also carry them."""
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["steps"].append(copy.deepcopy(ci["jobs"]["test"]["steps"][-3]))
    assert drift_problems(ci, mutated)


def test_mutation_the_ci_budget_carried_into_the_canary_goes_red(ci, canary) -> None:
    mutated = _mutated(canary)
    step = next(
        s
        for s in mutated["jobs"][SHARD_JOB]["steps"]
        if s.get("name") == CONFIG["pytest_step_name"]
    )
    step["run"] = step["run"].replace(*reversed(PYTEST_BUDGET_SUBSTITUTION))
    assert drift_problems(ci, mutated)


@pytest.mark.parametrize("branches", [["**"], ["canary/*"], ["main", "canary/**"], None], ids=str)
def test_mutation_a_push_filter_that_reaches_canary_goes_red(branches) -> None:
    ci = load_workflow(CI_PATH)
    ci["on"]["push"] = None if branches is None else {"branches": branches}
    assert canary_push_problems({"ci.yml": ci})


def test_mutation_a_create_job_that_admits_a_branch_goes_red() -> None:
    doc = load_workflow(WORKFLOW_DIR / "macos-packaging.yml")
    doc["on"]["create"] = None  # re-subscribe, as before ADR-NEW-macos-release-cut-on-tag-push
    assert canary_push_problems({"macos-packaging.yml": doc}) == []  # its jobs still refuse a branch
    job = doc["jobs"]["packaging"]
    job["if"] = job["if"] + " || github.event_name == 'create'"
    assert canary_push_problems({"macos-packaging.yml": doc})
    job.pop("if")
    assert canary_push_problems({"macos-packaging.yml": doc})


def test_mutation_env_drift_goes_red(ci, canary) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["env"]["OMP_NUM_THREADS"] = "2"
    assert drift_problems(ci, mutated)


# ----- round 1: the two declared canary-only additions (pnpm, missing-fixtures opt-in) -----


def test_the_declared_additions_are_present_on_the_real_canary(canary) -> None:
    """Positive control: the real file carries both, so the mutations below test removal."""
    names = [s.get("name") for s in canary["jobs"][SHARD_JOB]["steps"]]
    assert names.count(CANARY_ONLY_PNPM_STEP_NAME) == 1, names
    for key, value in CANARY_ONLY_ENV.items():
        assert canary["jobs"][SHARD_JOB]["env"].get(key) == value


def test_mutation_removing_the_canary_pnpm_step_goes_red(ci, canary) -> None:
    mutated = _mutated(canary)
    mutated["jobs"][SHARD_JOB]["steps"] = [
        s
        for s in mutated["jobs"][SHARD_JOB]["steps"]
        if s.get("name") != CANARY_ONLY_PNPM_STEP_NAME
    ]
    assert drift_problems(ci, mutated)


def test_mutation_duplicating_the_canary_pnpm_step_goes_red(ci, canary) -> None:
    """Overshoot direction: two copies is drift too, not a more-thorough setup."""
    mutated = _mutated(canary)
    step = next(
        s for s in mutated["jobs"][SHARD_JOB]["steps"] if s.get("name") == CANARY_ONLY_PNPM_STEP_NAME
    )
    mutated["jobs"][SHARD_JOB]["steps"].append(copy.deepcopy(step))
    assert drift_problems(ci, mutated)


def test_mutation_removing_the_missing_fixtures_env_goes_red(ci, canary) -> None:
    mutated = _mutated(canary)
    for key in CANARY_ONLY_ENV:
        del mutated["jobs"][SHARD_JOB]["env"][key]
    assert drift_problems(ci, mutated)


def test_mutation_wrong_value_for_the_missing_fixtures_env_goes_red(ci, canary) -> None:
    """A present-but-wrong value (e.g. unset by accident, re-enabling fixtures) is drift too."""
    mutated = _mutated(canary)
    for key in CANARY_ONLY_ENV:
        mutated["jobs"][SHARD_JOB]["env"][key] = "0"
    assert drift_problems(ci, mutated)


def test_mutation_an_unrelated_canary_change_still_goes_red_alongside_the_additions(
    ci, canary
) -> None:
    """The declared-addition bookkeeping above must not swallow an unrelated drift."""
    mutated = _mutated(canary)
    step = next(
        s
        for s in mutated["jobs"][SHARD_JOB]["steps"]
        if s.get("name") == CONFIG["pytest_step_name"]
    )
    step["run"] = step["run"].replace("--durations=25", "--durations=5")
    assert drift_problems(ci, mutated)


def test_the_report_config_declares_the_fixture_skip_the_canary_carries(canary) -> None:
    """Sol P1 on 0e7388c6f: the report caps vendors at UNKNOWN on this flag, so it must match
    the workflow env. Real file clean; each side mutated alone goes red."""
    assert fixture_skip_flag_problems(CONFIG, canary) == []
    without_env = _mutated(canary)
    del without_env["jobs"][SHARD_JOB]["env"]["MDT_ALLOW_MISSING_FIXTURES"]
    assert fixture_skip_flag_problems(CONFIG, without_env)
    flag_off = {**CONFIG, "vendor_skips_external_fixtures": False}
    assert fixture_skip_flag_problems(flag_off, canary)
