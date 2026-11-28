"""CI eval suite plan, prepare, collect, and report tests.

Shared helpers live in ``ci_eval_suite_support.py``. Submit/resume cases live in
``test_ci_eval_suite_submit.py`` (issue #11054 split).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from scripts.ci_eval_collection import collect_campaign, render_campaign_report
from scripts.ci_eval_suite import (
    CAMPAIGN_WINDOW_SKEW_MARGIN,
    CASE_COUNT,
    CampaignError,
    CommandResult,
    CommandRunner,
    main,
    validate_target,
    write_json,
)
from tests.ci_eval_suite_support import (
    _CollectListRunner,
    _campaign,
    _gh_created_at,
    _origin_ref_sha,
    _prepared_campaign_with_runs,
    _prepared_submit_fixture,
    _prepare_real_campaign,
    _run_row,
)


def test_plan_has_exactly_ten_unique_harmless_pr_cases(tmp_path):
    campaign = _campaign(tmp_path)

    assert len(campaign["cases"]) == CASE_COUNT == 10
    assert len({case["branch"] for case in campaign["cases"]}) == 10
    assert len({case["marker"] for case in campaign["cases"]}) == 10
    assert all(case["marker"].startswith(".ci-eval/cases/") for case in campaign["cases"])
    assert campaign["expected_workflows"] == ["CI", "Build docs"]


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("owner/repo", "owner/repo"),
        ("owner/repo", "owner/production-copy"),
        ("bad", "owner/repo-ci-eval"),
    ],
)
def test_target_guard_rejects_production_or_ambiguous_repositories(source, target):
    with pytest.raises(CampaignError):
        validate_target(source, target)


def test_manifest_is_json_serializable_and_keeps_workspace_absolute(tmp_path):
    campaign = _campaign(tmp_path)

    restored = json.loads(json.dumps(campaign))

    assert restored["workspace"] == str(tmp_path.resolve())
    assert restored["checkout"] == str((tmp_path / "checkout").resolve())


def test_report_requires_llm_assessment_and_surfaces_anomalies():
    result = {
        "run_id": "run-one",
        "source_repository": "owner/source",
        "source_ref": "main",
        "target_repository": "owner/source-ci-eval-run-one",
        "complete": True,
        "estimated_gross_cost_usd": 1.234,
        "anomalies": ["PR #2: missing workflow CI"],
        "cases": [
            {
                "number": 2,
                "url": "https://github.test/pull/2",
                "workflows": [
                    {
                        "workflow": "CI",
                        "url": None,
                        "status": "missing",
                        "conclusion": None,
                        "cost_usd": 0.0,
                    }
                ],
            }
        ],
    }

    report = render_campaign_report(result)

    assert "**$1.234**" in report
    assert "PR #2: missing workflow CI" in report
    assert "Required LLM assessment" in report
    assert "$af-evalsuite-ci" in report


def test_collect_matches_unique_pr_branches_when_monitored_runs_complete(tmp_path):
    campaign = _campaign(tmp_path)
    campaign["prepared_at"] = "2026-08-16T22:00:00+00:00"
    campaign["prs"] = [
        {
            "case_id": case["id"],
            "branch": case["branch"],
            "head_sha": f"sha-{case['id']}",
            "number": number,
            "url": f"https://github.test/pull/{number}",
        }
        for number, case in enumerate(campaign["cases"], 1)
    ]
    runs = []
    run_id = 100
    for pr in campaign["prs"]:
        for workflow in campaign["expected_workflows"]:
            runs.append(
                {
                    "databaseId": run_id,
                    "workflowName": workflow,
                    "status": "completed",
                    "conclusion": "success",
                    "url": f"https://github.test/runs/{run_id}",
                    "createdAt": "2026-08-16T22:01:00Z",
                    "updatedAt": "2026-08-16T22:02:00Z",
                    "headBranch": pr["branch"],
                    # Pull request workflows may expose a synthesized merge SHA.
                    "headSha": f"merge-{pr['head_sha']}",
                    "event": "pull_request",
                }
            )
            run_id += 1
    # The baseline push's own runs: without them coverage is incomplete.
    for baseline_id, workflow in ((1, "CI"), (2, "Build docs")):
        runs.append(
            {
                "databaseId": baseline_id,
                "workflowName": workflow,
                "status": "completed",
                "conclusion": "success",
                "url": f"https://github.test/runs/{baseline_id}",
                "createdAt": "2026-08-16T22:00:30Z",
                "updatedAt": "2026-08-16T22:01:30Z",
                "headBranch": campaign["base_branch"],
                "headSha": "baseline-sha",
                "event": "push",
            }
        )

    class FakeRunner:
        def run(self, args, *, cwd=None, check=True):
            if args[:3] == ["gh", "run", "list"]:
                return CommandResult(0, json.dumps(runs), "")
            if args[:2] == ["gh", "api"]:
                jobs = {
                    "jobs": [
                        {
                            "name": "bounded",
                            "labels": ["ubuntu-latest"],
                            "started_at": "2026-08-16T22:00:00Z",
                            "completed_at": "2026-08-16T22:00:30Z",
                            "conclusion": "success",
                            "html_url": "https://github.test/jobs/1",
                        }
                    ]
                }
                return CommandResult(0, json.dumps(jobs), "")
            raise AssertionError(args)

    result = collect_campaign(campaign, FakeRunner())

    assert result["complete"] is True
    assert result["monitored_runs_completed"] == 22
    assert result["estimated_gross_cost_usd"] == pytest.approx(22 * 0.006)
    assert result["anomalies"] == []


def test_prepare_records_campaign_window_before_baseline_push(tmp_path):
    before_prepare = datetime.now(UTC)
    prepared, runner, origin = _prepare_real_campaign(tmp_path)

    assert runner.push_argv is not None
    assert f"HEAD:refs/heads/{prepared['base_branch']}" in runner.push_argv
    assert runner.prepared_at_when_pushing, "prepared_at must already be persisted when the baseline push runs"
    assert prepared["state"] == "prepared"
    assert prepared["prepared_at"] == runner.prepared_at_when_pushing
    # The window opens a bounded skew margin early, never arbitrarily early:
    # an unbounded back-off would sweep unrelated older runs into the campaign.
    window = datetime.fromisoformat(prepared["prepared_at"])
    assert window >= before_prepare - CAMPAIGN_WINDOW_SKEW_MARGIN - timedelta(seconds=1)
    assert window <= before_prepare
    assert _origin_ref_sha(origin, prepared["base_branch"])


def test_prepare_resume_keeps_existing_prepared_at(tmp_path):
    campaign, manifest, _origin = _prepared_submit_fixture(tmp_path)
    original = "2026-08-16T21:59:00+00:00"
    campaign["prepared_at"] = original
    write_json(manifest, campaign)
    description = f"Disposable CI evaluation mirror [af-evalsuite-ci:{campaign['run_id']}]"

    class _ResumeGhStub(CommandRunner):
        def run(self, args, *, cwd=None, check=True):
            argv = list(args)
            if argv[0] == "git":
                raise AssertionError(argv)
            if argv[:3] == ["gh", "auth", "status"]:
                return CommandResult(0, "", "")
            if argv[:3] == ["gh", "repo", "view"]:
                return CommandResult(
                    0,
                    json.dumps({"description": description, "isPrivate": True}),
                    "",
                )
            raise AssertionError(argv)

    assert (
        main(
            [
                "prepare",
                "--resume",
                "--manifest",
                str(manifest),
                "--execute",
                "--confirm-target",
                campaign["target_repository"],
            ],
            runner=_ResumeGhStub(),
        )
        == 0
    )

    restored = json.loads(manifest.read_text(encoding="utf-8"))
    assert restored["prepared_at"] == original
    assert restored["state"] == "prepared"


@pytest.mark.parametrize("github_clock_behind_s", [0, 5])
def test_prepared_window_includes_baseline_runs_created_in_the_push_second(tmp_path, github_clock_behind_s):
    # GitHub's createdAt is whole seconds on GitHub's clock. The second BEFORE
    # prepare starts is the earliest stamp the baseline push's own runs can
    # carry with synchronized clocks, and a few seconds earlier still when
    # GitHub's clock trails this host's. The window must be open at both.
    campaign, runs, _baseline_created = _prepared_campaign_with_runs(
        tmp_path, github_clock_behind_s=github_clock_behind_s
    )

    result = collect_campaign(campaign, _CollectListRunner(runs))

    baseline_ids = {row["databaseId"] for row in result["campaign_runs"] if row.get("event") == "push"}
    assert baseline_ids == {1, 2}, "the baseline push's own CI / docs runs fell outside the window"
    assert result["monitored_runs_completed"] == 2 + 2 * CASE_COUNT
    # Control: admitting the baseline must not make coverage impossible. With
    # every in-window run finished, the campaign is complete and fully priced.
    assert result["complete"] is True
    assert result["anomalies"] == []
    assert result["estimated_gross_cost_usd"] > 0


@pytest.mark.parametrize("baseline_status", ["queued", "in_progress"])
def test_unfinished_baseline_run_keeps_coverage_incomplete(tmp_path, baseline_status):
    # Every PR workflow has completed, but the baseline push's CI is still
    # running, so its cost is unpriced. The snapshot must not claim complete
    # coverage (Codex P2 on PR #3943).
    campaign, runs, _baseline_created = _prepared_campaign_with_runs(tmp_path)
    baseline_ci = next(row for row in runs if row["databaseId"] == 1)
    baseline_ci["status"] = baseline_status
    baseline_ci["conclusion"] = None

    result = collect_campaign(campaign, _CollectListRunner(runs))

    assert all(workflow["status"] == "completed" for case in result["cases"] for workflow in case["workflows"]), (
        "fixture must have every PR workflow finished, or this test proves nothing"
    )
    assert result["complete"] is False
    incomplete = [item for item in result["anomalies"] if item.startswith("Coverage incomplete")]
    assert len(incomplete) == 1
    assert f"CI run 1 (push on {campaign['base_branch']}, {baseline_status})" in incomplete[0]
    assert "run 2 " not in incomplete[0], "a finished baseline run must not be reported as pending"


def test_unfinished_run_outside_the_window_does_not_block_coverage(tmp_path):
    # Overshoot control for the test above: only in-window campaign runs gate
    # completion. A run created before the window opened is not campaign spend,
    # so one still in flight must not hold the campaign incomplete forever.
    campaign, runs, baseline_created = _prepared_campaign_with_runs(tmp_path)
    stale = _run_row(
        run_id=50,
        workflow="CI",
        created_at=_gh_created_at(baseline_created - timedelta(hours=2)),
        branch=campaign["base_branch"],
        event="push",
    )
    stale["status"] = "in_progress"
    stale["conclusion"] = None
    runs.append(stale)

    result = collect_campaign(campaign, _CollectListRunner(runs))

    assert 50 not in {row["databaseId"] for row in result["campaign_runs"]}
    assert result["complete"] is True
    assert result["anomalies"] == []


@pytest.mark.parametrize("missing_workflow", ["CI", "Build docs"])
def test_missing_baseline_run_keeps_coverage_incomplete(tmp_path, missing_workflow):
    # GitHub never created or returned one of the baseline push's runs. With
    # no row to report as unfinished, the snapshot must still refuse to claim
    # complete coverage, because that run's cost is absent (Codex P2 on PR #3943).
    campaign, runs, _baseline_created = _prepared_campaign_with_runs(tmp_path)
    runs = [row for row in runs if not (row.get("event") == "push" and row["workflowName"] == missing_workflow)]

    result = collect_campaign(campaign, _CollectListRunner(runs))

    assert all(workflow["status"] == "completed" for case in result["cases"] for workflow in case["workflows"]), (
        "fixture must have every PR workflow finished, or this test proves nothing"
    )
    assert result["complete"] is False
    missing = [item for item in result["anomalies"] if "baseline push" in item]
    assert missing == [
        f"Coverage incomplete: baseline push on {campaign['base_branch']} has no run for: {missing_workflow}"
    ]


def test_baseline_run_on_another_branch_does_not_count(tmp_path):
    # Overshoot control: a push run of the right workflow on some other branch
    # is not the baseline push, so it must not satisfy the requirement.
    campaign, runs, _baseline_created = _prepared_campaign_with_runs(tmp_path)
    for row in runs:
        if row.get("event") == "push" and row["workflowName"] == "CI":
            row["headBranch"] = "not-the-base"

    result = collect_campaign(campaign, _CollectListRunner(runs))

    assert result["complete"] is False
    assert any(item.endswith("has no run for: CI") for item in result["anomalies"])
