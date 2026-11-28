"""A lander bundle train's CI must not queue behind the general PR backlog.

Mon 16 Nov 2026 (ADR-NEW-lander-train-ci-priority): round 2's train PR #15420 (cut
18:25:37Z) sat queued for 20 minutes behind about 213 PR runs while 11 landable PRs
waited behind it. Trains are the lander's main gate in bundle mode, so every ci.yml job
that carries the Trunk merge-queue route now also prefers the opt-in
``vars.CI_RUNS_ON_TRAIN`` pool, right after that route, for exactly one case: a
pull_request whose head is ``lander-train/*`` in this repository, opened by the lander's
GitHub App (REST login ``opendj-devops-trunk-merge[bot]``). A branch name alone never
qualifies, because any PR author controls a branch name.

Precedence is main-push reserve, then the ci:trunk-repair reserve, then the Trunk
merge-queue route, then this reserve, then each job's pool chain. Unset, the disjunct is
falsy and every route resolves exactly as before, so rollback is a variable delete.

The claims are EVALUATED with the expression evaluator from
test_ci_trunk_agentbox_pool.py, plus structural pins where byte identity is the claim.

Regression lines:
  - [if] a ci.yml job with the merge-queue route lacks the train reserve [then] a train queues behind PR load as #15420 did, [else stop].
  - [if] an unset CI_RUNS_ON_TRAIN resolves any job differently for any event [then] the change is not a no-op, [else stop].
  - [if] a set CI_RUNS_ON_TRAIN is taken by anything but a lander train [then] the reserve is not reserved, [else stop].
  - [if] a repair-labelled train or a push to main resolves to the train pool [then] the older reserves lost priority, [else stop].
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from tests.scripts.ci_runner_routes import (
    LANDER_APP_LOGIN,
    MAIN_RESERVED_JOBS,
    MERGE_QUEUE_DISJUNCT,
    TRAIN_DISJUNCT,
    TRAIN_GUARD,
    TRUNK_APP_LOGIN,
    without_train,
)
from tests.scripts.test_ci_trunk_agentbox_pool import LIVE_VARS, Event, resolve

pytestmark = pytest.mark.requirement("DEVOPS-15433")

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"

TRAIN = '["self-hosted","linux","main-only"]'
MAIN = '["self-hosted","linux","main-only-push"]'
MERGE_QUEUE = '["self-hosted","linux","mq"]'
ALL_VARS = {
    **LIVE_VARS,
    "CI_RUNS_ON_MAIN": MAIN,
    "CI_RUNS_ON_MERGE_QUEUE": MERGE_QUEUE,
    "CI_RUNS_ON_TRAIN": TRAIN,
}
UNSET_TRAIN = {k: v for k, v in ALL_VARS.items() if k != "CI_RUNS_ON_TRAIN"}

#: The lander train as #15420's REST payload described it (head lander-train/<id>,
#: author opendj-devops-trunk-merge[bot], head repo this repository).
TRAIN_PR = Event(
    "pull_request",
    "refs/pull/15420/merge",
    variables=ALL_VARS,
    head_ref="lander-train/20261116T182216Z",
    author=LANDER_APP_LOGIN,
)
# Each negative differs from the train in exactly the one fact it tests.
NOT_TRAINS = {
    "human-on-train-branch": replace(TRAIN_PR, author="a-human"),
    "fork-head": replace(TRAIN_PR, head_repo="someone/music-dj-tools"),
    "lander-app-other-branch": replace(TRAIN_PR, head_ref="lander-resolve/pr-1"),
    "trunk-draft": replace(TRAIN_PR, head_ref="trunk-merge/pr-1/abc", author=TRUNK_APP_LOGIN),
    "plain-pr": Event("pull_request", "refs/pull/2/merge", ("area:ci",), ALL_VARS, "af--feature"),
    "main-push": Event("push", "refs/heads/main", variables=ALL_VARS),
    "branch-push": Event("push", "refs/heads/lander-train/x", variables=ALL_VARS),
    "main-dispatch": Event("workflow_dispatch", "refs/heads/main", variables=ALL_VARS),
    "main-schedule": Event("schedule", "refs/heads/main", variables=ALL_VARS),
}
REPAIR_TRAIN = replace(TRAIN_PR, labels=("ci:trunk-repair",))
EVERY_EVENT = {"train": TRAIN_PR, "repair-train": REPAIR_TRAIN, **NOT_TRAINS}


def _jobs() -> dict:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


def _runs_on(job_id: str) -> str:
    return _jobs()[job_id]["runs-on"]


def _outcome(runs_on: str, event: Event) -> object:
    """The resolved runner, or the error type: the token jobs have no hosted fallback."""
    try:
        return resolve(runs_on, event)
    except json.JSONDecodeError as error:
        return type(error)


TRAIN_JOBS = sorted(MAIN_RESERVED_JOBS)


# --------------------------------------------------------------- structural


def test_the_train_reserve_sits_on_exactly_the_jobs_with_the_merge_queue_route() -> None:
    """if a merge-queue-routed job lacks the train reserve, or another job gains it, then fail"""
    jobs = _jobs()
    with_mq = {j for j, body in jobs.items() if MERGE_QUEUE_DISJUNCT in str(body.get("runs-on", ""))}
    with_train = {j for j, body in jobs.items() if "CI_RUNS_ON_TRAIN" in str(body.get("runs-on", ""))}
    assert with_mq == set(TRAIN_JOBS), with_mq ^ set(TRAIN_JOBS)
    assert with_train == with_mq, with_train ^ with_mq


@pytest.mark.parametrize("job_id", TRAIN_JOBS)
def test_every_routed_job_carries_the_train_reserve_once_right_after_the_merge_queue_route(
    job_id: str,
) -> None:
    """if a job drops, doubles or misplaces the train reserve then fail"""
    raw = _runs_on(job_id)
    assert raw == MAIN_RESERVED_JOBS[job_id], f"job {job_id!r} runs-on changed shape, got: {raw}"
    assert raw.count("vars.CI_RUNS_ON_TRAIN") == 1, raw
    assert raw.count(f"{MERGE_QUEUE_DISJUNCT} || {TRAIN_DISJUNCT} || ") == 1, raw


def test_the_guard_reads_the_event_name_first_and_has_no_default() -> None:
    """if the guard dereferences pull_request before event_name, or carries its own default, then fail"""
    assert TRAIN_GUARD.startswith("(github.event_name == 'pull_request' && ")
    assert f"{TRAIN_GUARD} && vars.CI_RUNS_ON_TRAIN" == TRAIN_DISJUNCT


def test_the_guard_names_the_same_app_as_the_train_charge_step() -> None:
    """if the runner guard and ci.yml's IS_LANDER_TRAIN guard drift apart then one of them is wrong"""
    text = CI.read_text(encoding="utf-8")
    charge_guard = (
        "github.event_name == 'pull_request' && "
        "github.event.pull_request.head.repo.full_name == github.repository && "
        "startsWith(github.head_ref, 'lander-train/') && "
        f"github.event.pull_request.user.login == '{LANDER_APP_LOGIN}'"
    )
    assert charge_guard in text, "the train charge step's guard moved; re-check the runner guard's login"


# ---------------------------------------------------------------- evaluated


def test_evaluator_control_sees_the_guard_fire_on_a_train_only() -> None:
    """if the evaluator cannot tell a train from the rest then nothing below is measured"""
    guard = "${{ " + TRAIN_GUARD + " }}"
    assert resolve(guard, TRAIN_PR) is True
    for name, event in NOT_TRAINS.items():
        assert resolve(guard, event) is not True, name


@pytest.mark.parametrize("job_id", TRAIN_JOBS)
def test_a_train_resolves_every_routed_job_to_the_train_pool(job_id: str) -> None:
    """if a train resolves any routed job off CI_RUNS_ON_TRAIN then it queues behind PRs"""
    assert resolve(_runs_on(job_id), TRAIN_PR) == json.loads(TRAIN)


@pytest.mark.parametrize("event_name", sorted(NOT_TRAINS))
@pytest.mark.parametrize("job_id", TRAIN_JOBS)
def test_only_trains_use_the_set_variable(job_id: str, event_name: str) -> None:
    """if any non-train event resolves unlike the route minus the reserve then it is not reserved"""
    raw = _runs_on(job_id)
    event = NOT_TRAINS[event_name]
    assert _outcome(raw, event) == _outcome(without_train(raw), event)


@pytest.mark.parametrize("job_id", TRAIN_JOBS)
def test_repair_and_main_push_keep_priority_over_the_train_pool(job_id: str) -> None:
    """if a repair-labelled train or a main push lands on the train pool then precedence broke"""
    raw = _runs_on(job_id)
    assert resolve(raw, REPAIR_TRAIN) == json.loads(LIVE_VARS["CI_RUNS_ON_MAIN_FIX"])
    assert resolve(raw, NOT_TRAINS["main-push"]) == json.loads(MAIN)


@pytest.mark.parametrize("variables", [UNSET_TRAIN, LIVE_VARS, {}], ids=["all-but-train", "live", "bare"])
@pytest.mark.parametrize("event_name", sorted(EVERY_EVENT))
@pytest.mark.parametrize("job_id", TRAIN_JOBS)
def test_unset_train_variable_is_exactly_todays_route(job_id: str, event_name: str, variables: dict[str, str]) -> None:
    """if an unset CI_RUNS_ON_TRAIN changes any route for any event then the PR is not a no-op"""
    raw = _runs_on(job_id)
    before = without_train(raw)
    assert before != raw
    event = replace(EVERY_EVENT[event_name], variables=variables)
    assert _outcome(raw, event) == _outcome(before, event)
