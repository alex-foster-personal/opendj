"""Dependency trees survive between jobs on the persistent self-hosted runners.

Every self-hosted job used to check out with `clean: true`, which deleted
node_modules, .venv and every cargo target dir, and then rebuilt them. On a
shared host that churn was a main cause of disk I/O saturation (nucbox, Thu
10 Sep 2026: io PSI full avg60 23-43%). A job that installs nothing still
wiped the trees for the next job on that runner, so the rule has to cover
every self-hosted checkout, not only the ones that install.

Requirements:
- ✔︎ Every self-hosted checkout keeps dependency trees and removes all other
  untracked and ignored paths right after checking out.
- ✔︎ A reused .venv is recreated when its interpreter is not the one a fresh
  job would build, and kept otherwise.
- ✔︎ A reused .venv is installed exactly, so it holds what a fresh fill would.
- ✔︎ Every self-hosted checkout fetches full history (`fetch-depth: 0`, or the
  narrow full-depth step in NARROW_CHECKOUT_JOBS), so no job leaves a shallow
  graft in a workspace the next job reuses.
- ✔︎ Every tree the clean step keeps is gitignored at any depth, so a tool
  that honors .gitignore never scans another branch's leftover build.

Acceptance tests:
- [if] a self-hosted checkout goes back to `clean: true`, or loses the clean
  step right after it [then] this fails [⛔️ if one job can wipe the trees
  every other job on its runner reuses].
- [if] the clean step stops removing build debris (dist/, .svelte-kit/, .env,
  a nested venv) [then] this fails [⛔️ if one branch's outputs leak into the
  next branch's run].
- [if] the clean step starts removing node_modules, the root .venv or a cargo
  target dir [then] this fails [⛔️ if the churn silently comes back].
- [if] the clean step leaves a linked
  odj-audio or odj-audio.exe in apps/audio-engine/target
  [then] this fails [⛔️ a job that never builds the engine tests another
  branch's binary: agbox2-6, Fri 9 Oct 2026, a full-scale sine read 0.486].
- [if] a self-hosted job runs bare `uv venv` [then] this fails [⛔️ uv refuses
  to create over an existing venv, so a reused workspace would go red].
- [if] a reused venv is filled any way but `ci_venv.sh --lock <committed
  pylock>` (an exact sync from a hash-pinned lock) [then] this fails [⛔️ if a
  reused venv tests another branch's packages, or a job resolves against the
  live index (issue #4252)].
- [if] the venv's interpreter reports another version, or does not run
  [then] it is recreated from the requested interpreter.
- [if] the venv's interpreter matches [then] it is kept, contents intact.
- [if] a self-hosted checkout drops `fetch-depth: 0` (or sets any other depth)
  [then] this fails [⛔️ a depth-1 fetch writes .git/shallow, and the next
  full-history job on that runner pays an `--unshallow` re-download: measured
  6.8 GB of the 11.2 GB of pack writes on nucbox in 48 h; see the
  uniform-checkout-depth ADR in private-path-redacted/].
- [if] the selector stops finding the history-dependent jobs (ci.yml test,
  fast, contracts, quality; adr-check) [then] this fails [⛔️ the depth rule
  would pass vacuously for the jobs whose results depend on history].
- [if] a tree the clean step keeps (node_modules, target, .venv) is not
  gitignored at some depth [then] this fails [⛔️ jscpd read a stale
  apps/audio-engine/target left by another branch's build as 13 clones, and
  the quality ratchet failed every PR those runners took, Tue 29 Sep 2026].
- [if] the ignore probe reports an ordinary source file as ignored [then]
  this fails [⛔️ an over-broad rule would pass the check above vacuously].
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
CLEAN_SCRIPT = REPO_ROOT / "scripts" / "ci_clean_untracked.sh"
VENV_SCRIPT = REPO_ROOT / "scripts" / "ci_venv.sh"
SELF_HOSTED_VAR_PREFIX = "vars.CI_RUNS_ON_"
#: The bifrost1 Windows runner (ADR-NEW-hosted-runner-exit): a single Windows host whose
#: Linux-shell hygiene (sudo, /proc, bash clean step) cannot run there. Its one job checks
#: out with clean: true, so it leaves no tree for a later job to inherit.
WINDOWS_RUNNER_VAR = "vars.CI_RUNS_ON_WINDOWS"
CHECKOUT_PREFIX = "actions/checkout@"
CLEAN_STEP_RUN = "scripts/ci_clean_untracked.sh"
FULL_HISTORY = 0
# Jobs whose results read history: progress-tree provenance, the 90-day
# hotspot report, and the origin/main ancestry guard. A positive control for
# the depth rule's selector.
HISTORY_DEPENDENT = {
    ("ci.yml", "fast"), ("ci.yml", "contracts"),
    ("ci.yml", "quality"), ("pr-body-gates.yml", "adr"),
}
#: History-dependent jobs that check out with a narrow, full-depth fetch step instead of
#: actions/checkout (main, the run's commit and the provenance branches only). That step
#: never leaves a shallow, filtered or sparse tree; tests/scripts/test_ci_fast_lane_checkout.py
#: runs its body against a real reused repository.
NARROW_CHECKOUT_STEP = "Check out the run's commit with main's history"
NARROW_CHECKOUT_JOBS = {("ci.yml", "test"), ("runner-canary.yml", "pytest")}
PYTHON = "3.11"
LOCK_SYNC_RE = re.compile(rf"^\s*scripts/ci_venv\.sh {re.escape(PYTHON)} --lock (\S+)\s*$", re.M)


#-----------------------------------------------------------------------------
# helpers
#-----------------------------------------------------------------------------
def _self_hosted_jobs() -> list[tuple[str, str, list[dict]]]:
    """(workflow, job, steps) for every job that can land on a persistent workspace."""
    found = []
    for path in sorted(WORKFLOW_DIR.glob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job_name, job in (doc.get("jobs") or {}).items():
            runs_on = str(job.get("runs-on", ""))
            if SELF_HOSTED_VAR_PREFIX in runs_on and WINDOWS_RUNNER_VAR not in runs_on:
                found.append((path.name, job_name, job.get("steps") or []))
    return found


def _checkout_jobs() -> list[tuple[str, str, list[dict]]]:
    return [
        (w, j, steps)
        for w, j, steps in _self_hosted_jobs()
        if any(str(s.get("uses", "")).startswith(CHECKOUT_PREFIX) for s in steps)
    ]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _touch(root: Path, *relpaths: str) -> None:
    for rel in relpaths:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")


def _run_venv_script(
    workdir: Path,
    *extra_args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    run_env = os.environ.copy()
    run_env.pop("VIRTUAL_ENV", None)
    if env is not None:
        run_env.update(env)
    return subprocess.run(
        ["bash", str(VENV_SCRIPT), PYTHON, *extra_args],
        cwd=workdir,
        capture_output=True,
        text=True,
        check=False,
        env=run_env,
    )


def _offline_uv_env(cache_dir: Path, home: Path) -> dict[str, str]:
    """Keep uv on the real interpreter and cache, with no network or downloads."""
    interpreter_dir = Path(sys.executable).resolve().parent
    uv_dir = Path(shutil.which("uv") or "").resolve().parent
    return {
        "PATH": f"/usr/bin:/bin:/usr/sbin:/sbin:{interpreter_dir}:{uv_dir}",
        "HOME": str(home),
        "UV_CACHE_DIR": str(cache_dir),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_OFFLINE": "1",
    }


def _installed_distribution_names(python: Path) -> set[str]:
    code = (
        "import importlib.metadata as m\n"
        "for dist in sorted(m.distributions(), key=lambda d: d.metadata['Name'].lower()):\n"
        "    print(dist.metadata['Name'].lower())\n"
    )
    result = subprocess.run(
        [str(python), "-c", code],
        capture_output=True,
        text=True,
        check=True,
    )
    return {line for line in result.stdout.splitlines() if line}


def _version_of(python: Path) -> str:
    return subprocess.run(
        [str(python), "-c", "import platform; print(platform.python_version())"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def _wanted_version() -> str:
    base = subprocess.run(
        ["uv", "python", "find", "--system", PYTHON], capture_output=True, text=True, check=True
    ).stdout.strip()
    return _version_of(Path(base))


def _fake_interpreter(workdir: Path, body: str) -> None:
    """A .venv whose python is a shell stub, with no pyvenv.cfg.

    Runs both recreate branches without a second real interpreter, and in the
    harshest shape: uv will not `--clear` a directory that is not a venv.
    """
    python = workdir / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    python.chmod(0o755)
    (workdir / ".venv" / "MARKER").write_text("stale", encoding="utf-8")


#-----------------------------------------------------------------------------
# structural policy
#-----------------------------------------------------------------------------
def test_selector_finds_the_self_hosted_checkouts() -> None:
    """Guards the rest: a selector that matches nothing proves nothing."""
    jobs = _checkout_jobs()
    assert len(jobs) >= 16, f"expected >=16 self-hosted checkout jobs, found {len(jobs)}"


@pytest.mark.parametrize("workflow,job", [(w, j) for w, j, _ in _checkout_jobs()])
def test_checkout_keeps_dependency_trees_and_cleans_right_after(workflow: str, job: str) -> None:
    steps = next(s for w, j, s in _checkout_jobs() if (w, j) == (workflow, job))
    idx = next(i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith(CHECKOUT_PREFIX))
    assert steps[idx].get("with", {}).get("clean") is False, (
        f"{workflow}:{job} checkout must set clean: false so node_modules/.venv/target survive"
    )
    after = steps[idx + 1] if idx + 1 < len(steps) else {}
    assert str(after.get("run", "")).strip() == CLEAN_STEP_RUN, (
        f"{workflow}:{job} step after checkout must run {CLEAN_STEP_RUN}, got {after!r}"
    )


def _checkout_with(steps: list[dict]) -> dict:
    step = next(s for s in steps if str(s.get("uses", "")).startswith(CHECKOUT_PREFIX))
    return step.get("with") or {}


def test_depth_selector_covers_the_history_dependent_jobs() -> None:
    """A depth rule whose selector misses the jobs that need history proves nothing."""
    selected = {(w, j) for w, j, _ in _checkout_jobs()}
    missing = HISTORY_DEPENDENT - selected
    assert not missing, f"history-dependent jobs fell out of the self-hosted selector: {missing}"


def test_narrow_checkout_jobs_carry_the_narrow_step_and_no_actions_checkout() -> None:
    """A job that leaves the actions/checkout selector must still check out through the
    one step whose reuse safety is proven, never through an untested fetch."""
    for workflow, job in sorted(NARROW_CHECKOUT_JOBS):
        steps = yaml.safe_load((WORKFLOW_DIR / workflow).read_text(encoding="utf-8"))["jobs"][job]["steps"]
        names = [s.get("name") for s in steps]
        assert names.count(NARROW_CHECKOUT_STEP) == 1, f"{workflow}:{job} lost the narrow checkout step"
        assert not any(str(s.get("uses", "")).startswith(CHECKOUT_PREFIX) for s in steps), (
            f"{workflow}:{job} checks out twice"
        )
        after = steps[names.index(NARROW_CHECKOUT_STEP) + 1].get("run")
        assert after == CLEAN_STEP_RUN, f"{workflow}:{job} step after checkout must run {CLEAN_STEP_RUN}"


@pytest.mark.parametrize("workflow,job", [(w, j) for w, j, _ in _checkout_jobs()])
def test_checkout_fetches_full_history_so_no_shallow_graft_is_left(workflow: str, job: str) -> None:
    """One depth for every job that shares a persistent workspace.

    actions/checkout v4 runs `git fetch --depth=1` for the default depth, which
    writes .git/shallow into the reused repository. The next `fetch-depth: 0`
    job on that runner then fetches with `--unshallow`, which re-downloads
    history the runner already holds (up to ~150 MB per fetch on a runner
    without a blob filter). A uniform depth means the workspace is never
    shallow, and every fetch is an incremental negotiation against local refs.
    """
    steps = next(s for w, j, s in _checkout_jobs() if (w, j) == (workflow, job))
    depth = _checkout_with(steps).get("fetch-depth")
    assert depth == FULL_HISTORY, (
        f"{workflow}:{job} checkout has fetch-depth={depth!r}; every self-hosted checkout "
        f"must set fetch-depth: {FULL_HISTORY} so it never leaves a shallow workspace behind"
    )


def test_self_hosted_jobs_never_run_bare_uv_venv() -> None:
    """uv refuses to create over an existing venv, and the workspace now keeps one."""
    offenders = [
        f"{w}:{j}:{s.get('name')}"
        for w, j, steps in _self_hosted_jobs()
        for s in steps
        if re.search(r"^\s*uv venv\b", str(s.get("run", "")), re.M)
    ]
    assert not offenders, f"use scripts/ci_venv.sh instead of bare uv venv: {offenders}"


def test_every_reused_venv_is_installed_exactly() -> None:
    provisioning = [
        (w, j, str(s["run"]))
        for w, j, steps in _self_hosted_jobs()
        for s in steps
        if "scripts/ci_venv.sh" in str(s.get("run", ""))
    ]
    # CONTROL: ci.yml (4 jobs), full-ci, docs and release-check provision this way.
    assert len(provisioning) >= 7, provisioning
    for w, j, run in provisioning:
        locks = LOCK_SYNC_RE.findall(run)
        assert len(locks) == 1, f"{w}:{j} must provision with `ci_venv.sh {PYTHON} --lock`: {run}"
        assert (REPO_ROOT / locks[0]).is_file(), f"{w}:{j} syncs an uncommitted lock: {locks[0]}"
        assert "uv pip install" not in run, f"{w}:{j} must not resolve on top of the lock: {run}"


#-----------------------------------------------------------------------------
# behavior: the clean script, run for real against a real git repo
#-----------------------------------------------------------------------------
KEPT = (
    "node_modules/pkg/index.js",
    "apps/webui/frontend/node_modules/.pnpm/lock.yaml",
    ".venv/bin/python",
    "apps/desktop/src-tauri/target/debug/app",
    "apps/webui/server/native/waveform/target/release/lib.so",
    "apps/audio-engine/target/release/deps/libsymphonia.rlib",
    # Only the linked binaries go: cargo's dep file and another crate's
    # same-named binary stay.
    "apps/audio-engine/target/release/odj-audio.d",
    "apps/other/target/release/odj-audio",
)
REMOVED = (
    # Runnable without a build (odj_audio_binary.find_binary), so another
    # branch's engine must not survive into this job.
    "apps/audio-engine/target/release/odj-audio",
    "apps/audio-engine/target/debug/odj-audio",
    "apps/audio-engine/target/release/odj-audio.exe",
    "apps/audio-engine/target/debug/odj-audio.exe",
    "dist/music_dj_tools-0.0.0-cp311-abi3.whl",
    "dist/waveform-consumer/bin/python",
    "apps/webui/frontend/.svelte-kit/generated/root.js",
    "apps/webui/frontend/build/index.html",
    ".env",
    "tools/nested/.venv/bin/python",
    "stray-untracked.txt",
)


# The clean script is the bash post-checkout step of the Linux and macOS
# self-hosted runners; the Windows runner service account has no bash on PATH
# (.github/workflows/windows-parity.yml), and directory symlinks need a privilege
# it lacks, so these run wherever a POSIX shell is the seam under test.
BASH = shutil.which("bash")
needs_posix_shell = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="ci_clean_untracked.sh is a POSIX bash step (Linux/macOS runners only); no bash here",
)


@needs_posix_shell
def test_clean_script_removes_debris_and_keeps_dependency_trees(tmp_path: Path) -> None:
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-q")
    _touch(repo, "tracked.txt", ".gitignore")
    (repo / ".gitignore").write_text("dist/\n.env\nbuild/\n.svelte-kit/\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=ci@example.invalid", "-c", "user.name=ci", "commit", "-qm", "init")
    _touch(repo, *KEPT, *REMOVED)

    result = subprocess.run(
        [str(BASH), str(CLEAN_SCRIPT)], cwd=repo, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    kept_missing = [p for p in KEPT if not (repo / p).exists()]
    debris_left = [p for p in REMOVED if (repo / p).exists()]
    assert not kept_missing, f"clean removed dependency trees it must keep: {kept_missing}"
    assert not debris_left, f"clean left build debris behind: {debris_left}"
    assert (repo / "tracked.txt").exists(), "clean must never touch tracked files"


@needs_posix_shell
def test_clean_script_removes_stale_submodule_metadata_when_head_has_no_gitmodules(
    tmp_path: Path,
) -> None:
    """[if] HEAD has no .gitmodules but the workspace still has submodule metadata [then] clean strips it."""
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-q")
    _touch(repo, "tracked.txt")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=ci@example.invalid", "-c", "user.name=ci", "commit", "-qm", "init")
    (repo / ".gitmodules").write_text(
        '[submodule "vendor/foo"]\n\tpath = vendor/foo\n\turl = https://example.invalid/foo.git\n',
        encoding="utf-8",
    )
    (repo / ".git" / "modules" / "vendor").mkdir(parents=True)

    result = subprocess.run(
        [str(BASH), str(CLEAN_SCRIPT)], cwd=repo, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert not (repo / ".gitmodules").exists()
    assert not (repo / ".git" / "modules").exists()
    assert "stale" in result.stdout


@needs_posix_shell
@pytest.mark.parametrize("link", ["apps/audio-engine/target", "apps/audio-engine/target/release"])
def test_clean_script_unlinks_symlinked_engine_dirs_without_following(
    tmp_path: Path, link: str
) -> None:
    """A symlinked target or profile dir is unlinked; the binary it points at survives."""
    repo = tmp_path / "ws"
    repo.mkdir()
    _git(repo, "init", "-q")
    _touch(repo, "tracked.txt")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.email=ci@example.invalid", "-c", "user.name=ci", "commit", "-qm", "init")
    outside = tmp_path / "outside"
    rel = "release/odj-audio" if link.endswith("/target") else "odj-audio"
    _touch(outside, rel)
    (repo / link).parent.mkdir(parents=True, exist_ok=True)
    (repo / link).symlink_to(outside, target_is_directory=True)

    result = subprocess.run(
        [str(BASH), str(CLEAN_SCRIPT)], cwd=repo, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stderr
    assert (outside / rel).is_file(), "clean followed a symlinked engine dir out of the checkout"
    assert not (repo / link).is_symlink(), f"clean left the symlinked {link} in place"


#-----------------------------------------------------------------------------
# invariant: every tree the clean script keeps is gitignored, at any depth
#-----------------------------------------------------------------------------
def _kept_tree_patterns() -> list[str]:
    """The `-e <pattern>` exemptions on the clean script's `git clean` line."""
    script = CLEAN_SCRIPT.read_text(encoding="utf-8").splitlines()
    lines = [ln for ln in script if ln.startswith("git clean ")]
    assert len(lines) == 1, f"expected one `git clean` line in {CLEAN_SCRIPT}, found {len(lines)}"
    patterns = re.findall(r"-e\s+(\S+)", lines[0])
    assert patterns, f"no -e exemptions parsed from {lines[0]!r}; the parser no longer matches"
    return patterns


def _probe_inside(pattern: str) -> str:
    """A path inside a kept tree that no subproject-specific ignore rule names."""
    if pattern.startswith("/"):
        return f"{pattern.lstrip('/')}/probe.txt"  # root-anchored: only the root copy is kept
    return f"apps/zz-new-subproject/{pattern}/debug/deps/probe.d"


def _is_gitignored(rel: str) -> bool:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "-q", "--no-index", rel],
        capture_output=True, text=True, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(
            f"git check-ignore could not answer for {rel} "
            f"(exit {result.returncode}): {result.stderr}"
        )
    return result.returncode == 0


def test_every_tree_the_runner_keeps_is_gitignored_at_any_depth() -> None:
    patterns = _kept_tree_patterns()
    unignored = [
        f"{p} (probe {_probe_inside(p)})" for p in patterns if not _is_gitignored(_probe_inside(p))
    ]
    assert not unignored, (
        "the clean step keeps these trees between jobs but .gitignore does not cover them, "
        f"so tools that honor .gitignore scan other branches' leftovers: {unignored}"
    )


def test_ignore_probe_reports_an_ordinary_source_file_as_not_ignored() -> None:
    """Negative control: the probe can say no, so the check above is not vacuous."""
    assert not _is_gitignored("apps/zz-new-subproject/src/main.rs")


#-----------------------------------------------------------------------------
# behavior: the venv script, run for real with uv
#-----------------------------------------------------------------------------
needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv is not on PATH")


@needs_uv
def test_venv_script_creates_a_missing_venv(tmp_path: Path) -> None:
    result = _run_venv_script(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "[venv] recreating .venv (missing)" in result.stdout
    assert _version_of(tmp_path / ".venv" / "bin" / "python") == _wanted_version()


@needs_uv
def test_venv_script_reuses_a_matching_venv_untouched(tmp_path: Path) -> None:
    assert _run_venv_script(tmp_path).returncode == 0
    marker = tmp_path / ".venv" / "MARKER"
    marker.write_text("kept", encoding="utf-8")

    result = _run_venv_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "[venv] reusing .venv" in result.stdout
    assert marker.read_text(encoding="utf-8") == "kept", "matching venv must be reused, not rebuilt"


@needs_uv
@pytest.mark.parametrize(
    "stub,reason",
    [("echo 3.10.0", "python 3.10.0, want"), ("exit 3", "interpreter does not run")],
)
def test_venv_script_recreates_a_wrong_or_broken_interpreter(
    tmp_path: Path, stub: str, reason: str
) -> None:
    _fake_interpreter(tmp_path, stub)

    result = _run_venv_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert reason in result.stdout, result.stdout
    assert not (tmp_path / ".venv" / "MARKER").exists(), "mismatched venv must be rebuilt"
    assert _version_of(tmp_path / ".venv" / "bin" / "python") == _wanted_version()


@needs_uv
def test_venv_script_installs_exactly_with_offline_venv(tmp_path: Path) -> None:
    """--sync must leave only lockfile packages, even when reusing a polluted venv."""
    project = tmp_path / "project"
    project.mkdir()
    cache = tmp_path / "uv-cache"
    home = tmp_path / "home"
    home.mkdir()
    offline = _offline_uv_env(cache, home)

    pyproject = """\
[project]
name = "ci-venv-exactness"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["certifi"]
"""
    (project / "pyproject.toml").write_text(pyproject, encoding="utf-8")

    locked = subprocess.run(
        ["uv", "lock"], cwd=project, capture_output=True, text=True, env=offline | {"UV_OFFLINE": "0"}
    )
    if "Failed to fetch" in locked.stderr:
        pytest.skip(f"this runner cannot reach the package index: {locked.stderr.strip()}")
    assert locked.returncode == 0, locked.stderr
    subprocess.run(["uv", "sync"], cwd=project, check=True, env=offline | {"UV_OFFLINE": "0"})

    expected = _installed_distribution_names(project / ".venv" / "bin" / "python")
    assert "certifi" in expected, f"seed sync must install certifi, got {sorted(expected)}"

    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            str(project / ".venv" / "bin" / "python"),
            "idna",
        ],
        cwd=project,
        check=True,
        env=offline | {"UV_OFFLINE": "0"},
    )
    polluted = _installed_distribution_names(project / ".venv" / "bin" / "python")
    assert polluted != expected, "pollution step must change the venv before the exact sync"

    result = _run_venv_script(project, "--sync", env=offline)
    assert result.returncode == 0, result.stderr or result.stdout

    actual = _installed_distribution_names(project / ".venv" / "bin" / "python")
    assert actual == expected, (
        f"offline --sync must match lockfile exactly: "
        f"missing={sorted(expected - actual)} extra={sorted(actual - expected)}"
    )


def test_scripts_are_executable() -> None:
    for script in (CLEAN_SCRIPT, VENV_SCRIPT):
        assert os.access(script, os.X_OK), f"{script} must be executable; workflows run it"
