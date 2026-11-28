"""Shared helpers for ci_eval_suite tests (issue #11054 split)."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.ci_eval_suite import (
    CampaignError,
    CommandResult,
    CommandRunner,
    build_campaign,
    main,
    write_json,
)


def _campaign(tmp_path: Path) -> dict:
    return build_campaign(
        source_repository="owner/music-dj-tools",
        source_ref="af--rekordbox-parity-ui",
        target_repository="owner/music-dj-tools-ci-eval-20260816",
        run_id="20260816t220000z",
        workspace=tmp_path,
    )


def _git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
    )
    return completed.stdout.strip()


def _origin_ref_sha(origin: Path, branch: str) -> str:
    return _git(origin, "rev-parse", f"refs/heads/{branch}")


def _prepared_submit_fixture(tmp_path: Path) -> tuple[dict, Path, Path]:
    campaign = _campaign(tmp_path)
    checkout = Path(campaign["checkout"])
    origin = tmp_path / "origin.git"
    manifest = tmp_path / "campaign.json"

    _git(tmp_path, "init", "--bare", str(origin))
    checkout.mkdir(parents=True)
    _git(checkout, "init", "-b", campaign["base_branch"])
    _git(checkout, "config", "user.name", "AF CI Eval Suite Test")
    _git(checkout, "config", "user.email", "ci-eval-test@example.com")
    _git(checkout, "config", "commit.gpgsign", "false")
    (checkout / "README").write_text("base\n", encoding="utf-8")
    _git(checkout, "add", "README")
    _git(checkout, "commit", "-m", "base")
    _git(checkout, "remote", "add", "origin", str(origin))
    _git(checkout, "push", "-u", "origin", "HEAD")

    campaign["state"] = "prepared"
    write_json(manifest, campaign)
    return campaign, manifest, origin


class _SubmitGhStub(CommandRunner):
    """Real git; stub only gh. First ``pr create`` fails to interrupt after push."""

    def __init__(self, target: str) -> None:
        self.target = target
        self.git_pushes: list[list[str]] = []
        self._create_calls = 0
        self._next_pr = 1

    def run(self, args, *, cwd=None, check=True):
        argv = list(args)
        if argv[0] == "git":
            if len(argv) > 1 and argv[1] == "push":
                self.git_pushes.append(argv)
            return super().run(argv, cwd=cwd, check=check)
        if argv[0] != "gh":
            raise AssertionError(argv)
        if argv[:3] == ["gh", "pr", "view"]:
            return CommandResult(1, "", "no pull requests found")
        if argv[:3] == ["gh", "pr", "create"]:
            self._create_calls += 1
            if self._create_calls == 1:
                result = CommandResult(1, "", "HTTP 502")
                if check:
                    detail = result.stderr.strip() or result.stdout.strip()
                    raise CampaignError(f"command failed ({result.returncode}): {detail}")
                return result
            number = self._next_pr
            self._next_pr += 1
            return CommandResult(0, f"https://github.test/{self.target}/pull/{number}\n", "")
        raise AssertionError(argv)


class _FirstPushFailsStub(_SubmitGhStub):
    """Real git except the first ``git push``, which fails before reaching origin."""

    def __init__(self, target: str) -> None:
        """Start with the first push armed to fail and every PR create succeeding."""
        super().__init__(target)
        self._create_calls = 1
        self._push_failed = False

    def run(self, args, *, cwd=None, check=True):
        """Interrupt the very first push; delegate everything else to the gh stub."""
        argv = list(args)
        if argv[:2] == ["git", "push"] and not self._push_failed:
            self._push_failed = True
            raise CampaignError("command failed (128): connection reset")
        return super().run(argv, cwd=cwd, check=check)


def _submit_argv(manifest: Path, target: str, *extra: str) -> list[str]:
    """Build the live submit argv for a manifest and confirmed target."""
    return ["submit", *extra, "--manifest", str(manifest), "--execute", "--confirm-target", target]


class _PrepareGhStub(CommandRunner):
    """Real git; stub only gh. Records whether prepared_at is on disk at push."""

    def __init__(
        self,
        *,
        origin: Path,
        manifest: Path,
        base_branch: str,
    ) -> None:
        self.origin = origin
        self.manifest = manifest
        self.base_branch = base_branch
        self.prepared_at_when_pushing: str | None = None
        self.push_argv: list[str] | None = None

    def run(self, args, *, cwd=None, check=True):
        argv = list(args)
        if argv[0] == "git":
            if len(argv) > 1 and argv[1] == "push":
                self.push_argv = argv
                if self.manifest.exists():
                    payload = json.loads(self.manifest.read_text(encoding="utf-8"))
                    self.prepared_at_when_pushing = payload.get("prepared_at")
            return super().run(argv, cwd=cwd, check=check)
        if argv[0] != "gh":
            raise AssertionError(argv)
        return self._run_gh(argv, check=check)

    def _run_gh(self, argv: list[str], *, check: bool) -> CommandResult:
        if argv[:3] == ["gh", "auth", "status"]:
            return CommandResult(0, "", "")
        if argv[:3] == ["gh", "repo", "view"]:
            return self._repo_view(argv, check=check)
        if argv[:3] == ["gh", "repo", "create"]:
            return CommandResult(0, "", "")
        if argv[:3] == ["gh", "repo", "clone"]:
            self._materialize_clone(Path(argv[4]))
            return CommandResult(0, "", "")
        if argv[:3] == ["gh", "repo", "edit"]:
            return CommandResult(0, "", "")
        raise AssertionError(argv)

    def _repo_view(self, argv: list[str], *, check: bool) -> CommandResult:
        if "description,isPrivate" in argv:
            result = CommandResult(1, "", "not found")
            if check:
                raise CampaignError(f"command failed ({result.returncode}): {result.stderr}")
            return result
        if ".sshUrl" in argv or "sshUrl" in argv:
            return CommandResult(0, f"{self.origin}\n", "")
        raise AssertionError(argv)

    def _materialize_clone(self, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        _git(dest, "init", "-b", self.base_branch)
        _git(dest, "config", "user.name", "AF CI Eval Suite Test")
        _git(dest, "config", "user.email", "ci-eval-test@example.com")
        _git(dest, "config", "commit.gpgsign", "false")
        (dest / "README").write_text("base\n", encoding="utf-8")
        _git(dest, "add", "README")
        _git(dest, "commit", "-m", "base")
        _git(dest, "remote", "add", "origin", str(dest.parent / "source.git"))


def _run_row(*, run_id: int, workflow: str, created_at: str, branch: str, event: str) -> dict:
    return {
        "databaseId": run_id,
        "workflowName": workflow,
        "status": "completed",
        "conclusion": "success",
        "url": f"https://github.test/runs/{run_id}",
        "createdAt": created_at,
        "updatedAt": created_at,
        "headBranch": branch,
        "headSha": f"sha-{run_id}",
        "event": event,
    }


class _CollectListRunner:
    def __init__(self, runs: list[dict]) -> None:
        self.runs = runs

    def run(self, args, *, cwd=None, check=True):
        if args[:3] == ["gh", "run", "list"]:
            return CommandResult(0, json.dumps(self.runs), "")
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


def _gh_created_at(moment: datetime) -> str:
    """Render a moment the way `gh run list` reports createdAt: whole seconds, Z."""
    return moment.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _prepare_real_campaign(tmp_path: Path) -> tuple[dict, _PrepareGhStub, Path]:
    """Run the real prepare path: real git and bare remote, only gh stubbed."""
    built = _campaign(tmp_path)
    manifest = tmp_path / "campaign.json"
    origin = tmp_path / "origin.git"
    write_json(manifest, built)
    _git(tmp_path, "init", "--bare", str(origin))
    runner = _PrepareGhStub(origin=origin, manifest=manifest, base_branch=built["base_branch"])
    argv = [
        "prepare",
        "--manifest",
        str(manifest),
        "--execute",
        "--confirm-target",
        built["target_repository"],
    ]
    assert main(argv, runner=runner) == 0
    return json.loads(manifest.read_text(encoding="utf-8")), runner, origin


def _submitted_rows(campaign: dict) -> list[dict]:
    return [
        {
            "case_id": case["id"],
            "branch": case["branch"],
            "head_sha": f"sha-{case['id']}",
            "number": number,
            "url": f"https://github.test/pull/{number}",
        }
        for number, case in enumerate(campaign["cases"], 1)
    ]


def _campaign_runs(campaign: dict, baseline_created: datetime) -> list[dict]:
    """Baseline push runs stamped in the push's own second, then every PR run.

    The baseline CI finishes LAST (updatedAt ten minutes after the push), well
    after every PR workflow has completed.
    """
    base = campaign["base_branch"]
    runs = []
    for run_id, workflow in ((1, "CI"), (2, "Build docs")):
        row = _run_row(
            run_id=run_id,
            workflow=workflow,
            created_at=_gh_created_at(baseline_created),
            branch=base,
            event="push",
        )
        row["updatedAt"] = _gh_created_at(baseline_created + timedelta(minutes=10))
        runs.append(row)
    run_id = 100
    for pr in campaign["prs"]:
        for workflow in campaign["expected_workflows"]:
            runs.append(
                _run_row(
                    run_id=run_id,
                    workflow=workflow,
                    created_at=_gh_created_at(baseline_created + timedelta(minutes=1)),
                    branch=pr["branch"],
                    event="pull_request",
                )
            )
            run_id += 1
    return runs


def _prepared_campaign_with_runs(tmp_path: Path, *, github_clock_behind_s: int = 0):
    before_prepare = datetime.now(UTC)
    built, _runner, _origin = _prepare_real_campaign(tmp_path)
    built["prs"] = _submitted_rows(built)
    baseline_created = before_prepare - timedelta(seconds=github_clock_behind_s)
    return built, _campaign_runs(built, baseline_created), baseline_created
