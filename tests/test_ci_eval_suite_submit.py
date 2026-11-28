"""Submit and resume paths for the CI eval suite (issue #11054 split)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from scripts.ci_eval_suite import CASE_COUNT, main, write_json
from tests.ci_eval_suite_support import (
    _FirstPushFailsStub,
    _SubmitGhStub,
    _git,
    _origin_ref_sha,
    _prepared_submit_fixture,
    _submit_argv,
)


def test_submit_resume_reuses_already_pushed_remote_branch(tmp_path, monkeypatch):
    campaign, manifest, origin = _prepared_submit_fixture(tmp_path)
    target = campaign["target_repository"]
    case_one_branch = campaign["cases"][0]["branch"]
    runner = _SubmitGhStub(target)
    submit_args = [
        "submit",
        "--manifest",
        str(manifest),
        "--execute",
        "--confirm-target",
        target,
    ]

    with pytest.raises(SystemExit) as interrupted:
        main(submit_args, runner=runner)
    assert interrupted.value.code == 2

    sha_after_interrupt = _origin_ref_sha(origin, case_one_branch)
    assert sha_after_interrupt

    crashed = json.loads(manifest.read_text(encoding="utf-8"))
    crashed["prs"] = []
    crashed.pop("pushed", None)
    write_json(manifest, crashed)
    # Recreate-from-base would mint a sibling commit; pin dates so that SHA
    # cannot collide with the already-pushed object and mask non-fast-forward.
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2020-01-02T00:00:00")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2020-01-02T00:00:00")

    assert main(["submit", "--resume", *submit_args[1:]], runner=runner) == 0

    assert _origin_ref_sha(origin, case_one_branch) == sha_after_interrupt
    for argv in runner.git_pushes:
        assert "--force" not in argv
        assert "--force-with-lease" not in argv
        assert not any(token.startswith("+") for token in argv[2:])

    submitted = json.loads(manifest.read_text(encoding="utf-8"))
    assert submitted["state"] == "submitted"
    assert len(submitted["prs"]) == CASE_COUNT
    assert all(row.get("number") and row.get("url") for row in submitted["prs"])
    assert submitted["prs"][0]["head_sha"] == sha_after_interrupt
    for case in campaign["cases"]:
        assert _origin_ref_sha(origin, case["branch"])


def test_submit_resume_after_interrupt_before_first_push_creates_branch(tmp_path):
    """Resume after a failed first push creates the branch once and finishes all cases."""
    campaign, manifest, origin = _prepared_submit_fixture(tmp_path)
    target = campaign["target_repository"]
    runner = _FirstPushFailsStub(target)

    with pytest.raises(SystemExit):
        main(_submit_argv(manifest, target), runner=runner)
    with pytest.raises(subprocess.CalledProcessError):
        _origin_ref_sha(origin, campaign["cases"][0]["branch"])

    assert main(_submit_argv(manifest, target, "--resume"), runner=runner) == 0

    submitted = json.loads(manifest.read_text(encoding="utf-8"))
    assert submitted["state"] == "submitted"
    assert [row["case_id"] for row in submitted["prs"]] == [case["id"] for case in campaign["cases"]]
    assert len({row["number"] for row in submitted["prs"]}) == CASE_COUNT
    for case, row in zip(campaign["cases"], submitted["prs"], strict=True):
        assert _origin_ref_sha(origin, case["branch"]) == row["head_sha"]


def test_submit_resume_refuses_conflicting_remote_branch(tmp_path, capsys):
    """A remote case branch that is not this campaign's case is reported, never reused or overwritten."""
    campaign, manifest, origin = _prepared_submit_fixture(tmp_path)
    target = campaign["target_repository"]
    branch = campaign["cases"][0]["branch"]
    checkout = Path(campaign["checkout"])
    _git(checkout, "switch", "-c", branch)
    (checkout / "foreign.txt").write_text("someone else\n", encoding="utf-8")
    _git(checkout, "add", "foreign.txt")
    _git(checkout, "commit", "-m", "foreign")
    _git(checkout, "push", "origin", branch)
    _git(checkout, "switch", campaign["base_branch"])
    foreign_sha = _origin_ref_sha(origin, branch)
    runner = _SubmitGhStub(target)

    with pytest.raises(SystemExit) as refused:
        main(_submit_argv(manifest, target, "--resume"), runner=runner)

    assert refused.value.code == 2
    assert "remote branch conflict" in capsys.readouterr().err
    assert _origin_ref_sha(origin, branch) == foreign_sha
    assert runner.git_pushes == []
    assert runner._create_calls == 0
