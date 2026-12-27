"""ci.yml `test` job (pytest fast lane): the narrow, full-depth checkout step.

actions/checkout's `fetch-depth: 0` fetches every branch and tag. At about 3,500
branches that became a 6,800-object pack and 114 to 138 s on nucbox's home link,
past the step's 2 min limit (61 false reds in 6 h, Tue 17 Nov 2026). The fast lane
reads only main's history, the run's commit and the progress tree's provenance
SHAs, so its checkout step fetches exactly those, at full depth.

The step body is read from the workflow and run by bash against real git
repositories: a file:// "server" and a workspace reused from an earlier job, the
shape every persistent self-hosted runner has.

Regression lines:
  - if the step fetches another branch's objects then broken (the all-refs fetch is back)
  - if the step leaves .git/shallow, a blob filter or a sparse tree then broken (the
    next job on the runner inherits it, tests/scripts/test_ci_workspace_reuse.py)
  - if a shallow workspace is not completed then broken
  - if HEAD is not the run's commit, or origin/main is not the server's main, then broken
  - if a provenance branch is not fetched then broken (private-path-redacted cites
    SHAs that live only on af--ai-sidebar)
  - if an absent provenance branch fails the step then broken (the canary mirror has
    only main)
  - if the token is written to .git/config then broken
  - if a workspace with files but no .git fails the shard, or its old files survive the
    checkout, then broken (#17329)
  - if a workspace with another repository's origin is checked out over then broken
  - if the next job's all-refs fetch and checkout cannot run on the left repository then broken
  - if the step loses the hygiene step before it or the clean step right after it then broken
  - if a sparse, blob-filtered workspace is widened before the step's credentials are set
    then broken (the lazy promisor fetch asks for a username, exit 128, nightly run
    46214163905)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
JOB = "test"
STEP_NAME = "Check out the run's commit with main's history"
HYGIENE_NAME = "Reclaim workspace ownership before checkout"
CLEAN_RUN = "scripts/ci_clean_untracked.sh"
PROVENANCE_BRANCH = "af--ai-sidebar"
OWNER_REPO = ("owner", "repo")
PR_REF = "refs/pull/7/merge"
IDENTITY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")


#: The step is a POSIX bash body run on Linux runners (and the canary's Linux VMs);
#: the Windows runner service account has no bash on PATH (windows-parity.yml), so the
#: tests that execute it run wherever bash and git are the seam under test.
BASH = shutil.which("bash")
GIT = shutil.which("git")
needs_bash_and_git = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None or GIT is None,
    reason="the checkout step is a POSIX bash body driving real git (Linux/macOS only); no bash or git here",
)


# -----------------------------------------------------------------------------
# helpers
# -----------------------------------------------------------------------------
def _job_steps() -> list[dict]:
    return yaml.safe_load(CI_PATH.read_text(encoding="utf-8"))["jobs"][JOB]["steps"]


def _step() -> dict:
    (step,) = [s for s in _job_steps() if s.get("name") == STEP_NAME]
    return step


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        [str(GIT), "-C", str(repo), *IDENTITY, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(work: Path, name: str, content: str) -> str:
    (work / name).write_text(content, encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", name)
    return _git(work, "rev-parse", "HEAD")


def _blob(repo: Path, content: str) -> str:
    return subprocess.run(
        [str(GIT), "-C", str(repo), "hash-object", "--stdin"],
        input=content,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _has_object(repo: Path, oid: str) -> bool:
    return subprocess.run([str(GIT), "-C", str(repo), "cat-file", "-e", oid], check=False).returncode == 0


class World:
    """A server with main, a provenance branch, many other branches and a PR merge ref,
    and a workspace that a full-history job checked out before any of the new work."""

    def __init__(self, root: Path, provenance: bool = True) -> None:
        self.root = root
        self.server = root / "srv" / OWNER_REPO[0] / OWNER_REPO[1]
        self.url = f"file://{root / 'srv'}/{OWNER_REPO[0]}/{OWNER_REPO[1]}"
        self.work = root / "work"
        self.ws = root / "ws"
        self.work.mkdir()
        _git(self.work, "init", "-q", "-b", "main")
        _commit(self.work, "base.txt", "base\n")
        if provenance:
            _git(self.work, "checkout", "-q", "-b", PROVENANCE_BRANCH)
            self.provenance_sha = _commit(self.work, "sidebar.txt", "sidebar\n")
            _git(self.work, "checkout", "-q", "main")
        subprocess.run([str(GIT), "clone", "-q", "--bare", str(self.work), str(self.server)], check=True)
        _git(self.server, "config", "uploadpack.allowReachableSHA1InWant", "true")
        subprocess.run([str(GIT), "clone", "-q", self.url, str(self.ws)], check=True)
        # New work after the workspace's last fetch: main moves, other branches appear,
        # and a PR's merge ref is the run's commit.
        _git(self.work, "remote", "add", "srv", str(self.server))
        self.main_tip = _commit(self.work, "main2.txt", "main 2\n")
        self.other_blobs = []
        for i in range(20):
            _git(self.work, "checkout", "-q", "-b", f"feature-{i}", "main")
            content = f"feature {i} only\n"
            _commit(self.work, f"f{i}.txt", content)
            self.other_blobs.append(_blob(self.work, content))
        _git(self.work, "checkout", "-q", "-b", "pr", "main")
        _commit(self.work, "pr.txt", "pr\n")
        _git(self.work, "checkout", "-q", "main")
        _git(self.work, "checkout", "-q", "--detach", "main")
        _git(self.work, "merge", "-q", "--no-ff", "-m", "merge pr", "pr")
        self.merge_sha = _git(self.work, "rev-parse", "HEAD")
        _git(self.work, "checkout", "-q", "main")
        _git(self.work, "push", "-q", "srv", "--all")
        _git(self.work, "push", "-q", "srv", f"{self.merge_sha}:{PR_REF}")

    def run(self, ref: str, sha: str, *, workspace: Path | None = None) -> subprocess.CompletedProcess:
        step = _step()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update({k: str(v) for k, v in step["env"].items() if not str(v).startswith("${{")})
        env.update(
            {
                "CHECKOUT_URL": self.url,
                "CHECKOUT_REF": ref,
                "CHECKOUT_SHA": sha,
                "CHECKOUT_TOKEN": "test-token-not-a-secret",
                "GITHUB_WORKSPACE": str(workspace or self.ws),
                "GIT_CONFIG_NOSYSTEM": "1",
                "HOME": str(self.root),
            }
        )
        return subprocess.run(
            [str(BASH), "-c", step["run"]], env=env, capture_output=True, text=True, check=False, timeout=120
        )


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


# -----------------------------------------------------------------------------
# workflow shape
# -----------------------------------------------------------------------------
def test_the_fast_lane_uses_the_narrow_step_not_an_all_refs_checkout() -> None:
    steps = _job_steps()
    assert not [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout@")]
    step = _step()
    assert step["timeout-minutes"] == 2, "the shard's pre-pytest bounds must fit under the 115 min job cap"
    body = step["run"]
    for banned in (
        "--depth",
        "--filter",
        "sparse-checkout set",
        "sparse-checkout init",
        "--sparse",
        "+refs/heads/*:",
        "+refs/tags/*:",
        "git clean",
    ):
        assert banned not in body, f"the checkout step must not use {banned!r}"
    assert step["env"]["PROVENANCE_BRANCHES"].split() == [PROVENANCE_BRANCH]


def test_hygiene_runs_before_the_step_and_the_clean_step_right_after() -> None:
    steps = _job_steps()
    index = steps.index(_step())
    assert [s.get("name") for s in steps[:index]].count(HYGIENE_NAME) == 1
    assert steps[index + 1].get("run") == CLEAN_RUN


# -----------------------------------------------------------------------------
# behaviour against real repositories
# -----------------------------------------------------------------------------
@needs_bash_and_git
def test_a_pr_run_fetches_main_provenance_and_the_merge_commit_only(world: World) -> None:
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(world.ws, "rev-parse", "HEAD") == world.merge_sha
    assert _git(world.ws, "rev-parse", "refs/remotes/origin/main") == world.main_tip
    assert _git(world.ws, "rev-parse", f"refs/remotes/origin/{PROVENANCE_BRANCH}") == world.provenance_sha
    fetched = [b for b in world.other_blobs if _has_object(world.ws, b)]
    assert fetched == [], f"the step fetched {len(fetched)} other-branch blobs"
    assert not (world.ws / ".git" / "shallow").exists()
    config = (world.ws / ".git" / "config").read_text(encoding="utf-8")
    assert "extraheader" not in config and "test-token" not in config


@needs_bash_and_git
def test_a_sparse_workspace_left_by_an_earlier_job_gets_its_full_tree(world: World) -> None:
    _git(world.ws, "sparse-checkout", "set", "--no-cone", "/base.txt")
    assert not (world.ws / "main2.txt").exists(), "CONTROL: the workspace must start sparse"
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (world.ws / "main2.txt").is_file() and (world.ws / "pr.txt").is_file()
    assert _git(world.ws, "config", "--bool", "core.sparseCheckout") == "false"


def test_the_sparse_tree_is_widened_only_after_the_credentials_are_set() -> None:
    """[if] an earlier job left a sparse, blob-filtered clone [then] widening it lazily
    fetches blobs, so the step's credentials and GIT_TERMINAL_PROMPT=0 come first,
    [else stop]"""
    body = _step()["run"]
    widen = body.index("git sparse-checkout disable")
    assert body.index('export GIT_CONFIG_VALUE_0=') < widen
    assert body.index("export GIT_TERMINAL_PROMPT=0") < widen


@needs_bash_and_git
def test_a_sparse_blob_filtered_workspace_gets_its_full_tree(world: World) -> None:
    _git(world.server, "config", "uploadpack.allowFilter", "true")
    shutil.rmtree(world.ws)
    subprocess.run(
        [str(GIT), "clone", "-q", "--filter=blob:none", "--sparse", world.url, str(world.ws)], check=True
    )
    _git(world.ws, "sparse-checkout", "set", "--no-cone", "/base.txt")
    assert _git(world.ws, "config", "remote.origin.promisor") == "true", "CONTROL: a partial clone"
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (world.ws / "main2.txt").is_file() and (world.ws / "pr.txt").is_file()


@needs_bash_and_git
def test_a_persisted_credential_header_is_removed(world: World) -> None:
    key = f"http.{world.url.rsplit('/', 2)[0]}/.extraheader"
    _git(world.ws, "config", "--local", "--add", key, "AUTHORIZATION: basic stale")
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "stale" not in (world.ws / ".git" / "config").read_text(encoding="utf-8")


@needs_bash_and_git
def test_a_push_run_checks_out_the_branch(world: World) -> None:
    result = world.run("refs/heads/main", world.main_tip)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(world.ws, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert _git(world.ws, "rev-parse", "HEAD") == world.main_tip


@needs_bash_and_git
def test_a_shallow_workspace_is_completed(world: World) -> None:
    _git(world.ws, "fetch", "-q", "--depth=1", "origin", "main")
    assert (world.ws / ".git" / "shallow").exists(), "CONTROL: the workspace must start shallow"
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (world.ws / ".git" / "shallow").exists()
    assert int(_git(world.ws, "rev-list", "--count", "HEAD")) >= 4


@needs_bash_and_git
def test_a_fresh_workspace_is_initialised(world: World, tmp_path: Path) -> None:
    fresh = tmp_path / "fresh"
    result = world.run(PR_REF, world.merge_sha, workspace=fresh)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(fresh, "rev-parse", "HEAD") == world.merge_sha
    assert _git(fresh, "remote", "get-url", "origin") == world.url
    assert "has no main history; seeding it here, with no low-speed abort" in result.stdout


@needs_bash_and_git
def test_a_reused_workspace_keeps_the_low_speed_abort(world: World) -> None:
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "seeding it here" not in result.stdout


@needs_bash_and_git
def test_files_without_a_repository_are_listed_then_replaced(world: World, tmp_path: Path) -> None:
    """A disk cleanup deleted a live checkout and the job's later steps recreated the folder without .git: refusing
    it failed every later shard on that runner for six hours (windows-box-wsl-4, Fri 25 Dec 2026, #17329)."""
    stray = tmp_path / "stray"
    (stray / ".reports").mkdir(parents=True)
    (stray / ".reports" / "left.xml").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x", encoding="utf-8")
    (stray / "link").symlink_to(outside)
    result = world.run(PR_REF, world.merge_sha, workspace=stray)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "holds files but no .git" in result.stdout and ".reports" in result.stdout
    assert _git(stray, "rev-parse", "HEAD") == world.merge_sha
    assert not (stray / ".reports").exists() and not (stray / "link").exists()
    assert (outside / "keep.txt").exists(), "if emptying follows a link out of the workspace then broken"


@needs_bash_and_git
def test_another_repositorys_workspace_is_refused(world: World) -> None:
    _git(world.ws, "remote", "set-url", "origin", "file:///elsewhere/repo")
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode != 0
    assert "workspace origin is file:///elsewhere/repo" in result.stdout


@needs_bash_and_git
def test_an_absent_provenance_branch_warns_and_still_checks_out(tmp_path: Path) -> None:
    mirror = World(tmp_path, provenance=False)
    result = mirror.run(PR_REF, mirror.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"::warning::provenance branch {PROVENANCE_BRANCH} is absent" in result.stdout
    assert _git(mirror.ws, "rev-parse", "HEAD") == mirror.merge_sha


@needs_bash_and_git
def test_the_next_jobs_all_refs_checkout_runs_on_the_left_repository(world: World) -> None:
    result = world.run(PR_REF, world.merge_sha)
    assert result.returncode == 0, result.stdout + result.stderr
    # What actions/checkout with fetch-depth: 0 runs in the next job on this runner.
    _git(
        world.ws,
        "fetch",
        "-q",
        "--prune",
        "--no-recurse-submodules",
        "origin",
        "+refs/heads/*:refs/remotes/origin/*",
        "+refs/tags/*:refs/tags/*",
    )
    _git(world.ws, "checkout", "-q", "--force", "-B", "main", "refs/remotes/origin/main")
    _git(world.ws, "fsck", "--connectivity-only", "--no-progress")
    assert all(_has_object(world.ws, b) for b in world.other_blobs)
