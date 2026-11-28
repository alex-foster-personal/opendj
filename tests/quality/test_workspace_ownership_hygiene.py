"""Pre-checkout workspace-ownership hygiene for the persistent self-hosted runners.

A self-hosted runner reuses one workspace between jobs. `actions/checkout`
cleans that tree as the runner user, so a single root-owned file in it fails
the unlink with EACCES, kills checkout at step 2, and leaves every later step
SKIPPED -- a red run carrying no test evidence at all (issue #1338, which
reddened trunk twice and at least 5 open PRs).

Requirements:
- ✔︎ ✅ 🎯 Every self-hosted job that checks out reclaims workspace ownership first.
- ✔︎ ✅ 🎯 Every self-hosted workflow keeps .pyc out of the workspace.
- ✔︎ ✅ 🎯 The hygiene step reports what it scanned and what it reclaimed.
- ✔︎ ✅ 🎯 Reclaiming repairs a tree the runner user cannot otherwise unlink.
- ✔︎ ✅ 🎯 The hygiene step names the offending entries, not just how many.
- ✔︎ ✅ 🎯 No root package install holds the workspace as its working directory.
- ✔︎ ✅ 🎯 A git lock left by a killed checkout is cleared before the next checkout.

Acceptance tests:
- [if] a self-hosted job checks out with no hygiene step immediately before it
  [then] this fails [⛔️ if a new workflow reintroduces the EACCES class].
- [if] a self-hosted workflow drops PYTHONDONTWRITEBYTECODE [then] this fails.
- [if] the hygiene step stops printing scanned= and reclaimed= [then] this fails
  [⛔️ if the log can no longer tell "ran, found nothing" from "never ran"].
- [if] the step leaves behind a root-owned file the runner user cannot unlink
  [then] this fails [⛔️ if the repair is believed rather than measured].
- [if] the step repairs a root-owned tree without printing the owner, UTC mtime
  and path of what it repaired [then] this fails [⛔️ if the next recurrence is
  again unattributable, which is what #1338 actually cost].
- [if] the step prints an offender listing for a clean tree [then] this fails
  [⛔️ if the listing is a constant rather than a measurement].
- [if] a workflow runs apt-get through sudo instead of scripts/ci_apt_install.sh [then] this
  fails [⛔️ if a root process regains the workspace as its cwd].
- [if] a hygiene step leaves the .git lock a killed checkout left [then] this
  fails [⛔️ if one cancelled run turns a runner into an instant-red sink];
  [if] it deletes the lock of a git still running there [then] this fails.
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

from tests.platform_capabilities import posix_bash_or_skip

WORKFLOW_DIR = Path(__file__).resolve().parents[2] / ".github" / "workflows"

# Any `vars.CI_RUNS_ON_*` can point a job at a self-hosted runner, and a
# self-hosted runner reuses its workspace between jobs. Matched by prefix
# rather than by an explicit list so a new runner variable cannot add an
# uncovered job silently: CI_RUNS_ON_LINUX, CI_RUNS_ON_E2E and
# CI_RUNS_ON_UNPRIVILEGED_LINUX (nucbox; stable-evidence and ci-error-sink
# since #11341) are among those in use.
SELF_HOSTED_VAR_PREFIX = "vars.CI_RUNS_ON_"
#: The bifrost1 Windows runner (ADR-NEW-hosted-runner-exit): a single Windows host whose
#: Linux-shell hygiene (sudo, /proc, bash clean step) cannot run there. Its one job checks
#: out with clean: true, so it leaves no tree for a later job to inherit.
WINDOWS_RUNNER_VAR = "vars.CI_RUNS_ON_WINDOWS"
#: The self-hosted macOS runners (ADR-NEW-macos-runners-skip-linux-workspace-hygiene).
#: The hygiene block is Linux-only (sudo chown, /proc/self/mountinfo, GNU find), and no
#: macOS job runs as root, so nothing can leave a root-owned tree there. Each macOS
#: job checks out with clean: false and owns its own cleanup step instead.
MACOS_RUNNER_VAR_PREFIX = "vars.CI_RUNS_ON_MAC_"
NON_LINUX_RUNNER_VARS = (WINDOWS_RUNNER_VAR, MACOS_RUNNER_VAR_PREFIX)
HYGIENE_NAME = "Reclaim workspace ownership before checkout"
CHECKOUT_PREFIX = "actions/checkout@"
#: The fleet CI hosts' only root file action (fleet-af #742). It accepts only paths inside a
#: runner work tree, so fixtures that use it live under RUNNER_TEMP rather than tmp_path.
OWN_HELPER = "/usr/local/sbin/ci-workspace-own"


#-----------------------------------------------------------------------------
# helpers
#-----------------------------------------------------------------------------
def _workflow_docs() -> dict[str, dict]:
    """Every workflow file parsed, keyed by filename."""
    return {p.name: yaml.safe_load(p.read_text()) for p in sorted(WORKFLOW_DIR.glob("*.yml"))}


def _runs_on_persistent_workspace(job: dict) -> bool:
    runs_on = str(job.get("runs-on", ""))
    return SELF_HOSTED_VAR_PREFIX in runs_on and not _runs_on_non_linux(runs_on)


def _runs_on_non_linux(runs_on: str) -> bool:
    return any(var in runs_on for var in NON_LINUX_RUNNER_VARS)


def _self_hosted_jobs_with_checkout() -> list[tuple[str, str, list[dict]]]:
    """(workflow, job, steps) for every persistent-workspace job that checks out."""
    found = []
    for name, doc in _workflow_docs().items():
        for job_name, job in (doc.get("jobs") or {}).items():
            if not _runs_on_persistent_workspace(job):
                continue
            steps = job.get("steps") or []
            if any(str(s.get("uses", "")).startswith(CHECKOUT_PREFIX) for s in steps):
                found.append((name, job_name, steps))
    return found


def _hygiene_script() -> str:
    """The hygiene step's shell body, read from the workflow rather than copied."""
    for _, _, steps in _self_hosted_jobs_with_checkout():
        for step in steps:
            if step.get("name") == HYGIENE_NAME:
                return str(step["run"])
    raise AssertionError(f"no step named {HYGIENE_NAME!r} in any self-hosted workflow")


def _find_branch_script(helper: str = "/nonexistent/ci-workspace-own") -> str:
    """The hygiene body with the fleet helper pointed elsewhere.

    The default (a path that does not exist) selects the raw-sudo find branch a GitHub-hosted
    runner takes, so the sudo shim can exercise its logic unprivileged on any host, including a
    fleet host where the real helper is installed and raw sudo find is refused.
    """
    script = _hygiene_script()
    assert script.count(OWN_HELPER) == 2, f"expected the helper test and call, got: {script!r}"
    return script.replace(OWN_HELPER, helper)


def _run_script(
    script: str, workspace: Path | str, extra_path: str | None = None
) -> subprocess.CompletedProcess:
    env = dict(os.environ, GITHUB_WORKSPACE=str(workspace))
    if extra_path:
        env["PATH"] = f"{extra_path}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        [posix_bash_or_skip(), "-c", script], env=env, capture_output=True, text=True, check=False
    )


def _sudo_shim(tmp_path: Path) -> str:
    """A `sudo` that just runs the command, so the LOGIC is testable unprivileged."""
    shim_dir = tmp_path / "shim"
    shim_dir.mkdir()
    shim = shim_dir / "sudo"
    shim.write_text('#!/bin/sh\n[ "$1" = -n ] && shift\nexec "$@"\n')
    shim.chmod(0o755)
    return str(shim_dir)


def _root_mode() -> str | None:
    """How this host can plant root-owned files: the fleet helper, raw sudo chown, or not at all."""
    if os.path.exists(OWN_HELPER) and os.environ.get("RUNNER_TEMP"):
        return "helper"
    if shutil.which("sudo") is None:
        return None
    probe = subprocess.run(["sudo", "-n", "-l", "chown"], capture_output=True, check=False)
    return "sudo" if probe.returncode == 0 else None


def _give_root(path: Path) -> None:
    if _root_mode() == "helper":
        subprocess.run(["sudo", "-n", OWN_HELPER, "give-root", str(path)], check=True)
    elif _root_mode() == "sudo":
        subprocess.run(["sudo", "-n", "chown", "-R", "0:0", str(path)], check=True)
    else:
        raise AssertionError("no way to plant root-owned files on this host")


needs_root = pytest.mark.skipif(
    _root_mode() is None,
    reason="needs the fleet ci-workspace-own helper or passwordless sudo chown; runs on CI runners",
)


@pytest.fixture
def root_tmp(tmp_path: Path):
    """A scratch dir root-owned files may be planted in, handed back to us afterwards.

    Fails loudly rather than leaving root-owned files in the temp tree of a
    persistent runner. If the body already failed, Python chains the two so the
    original failure stays visible.
    """
    if _root_mode() == "helper":
        base = Path(os.environ["RUNNER_TEMP"]) / f"hygiene-{os.getpid()}-{tmp_path.name}"
        base.mkdir()
        cleanup = ["sudo", "-n", OWN_HELPER, "reclaim", str(base)]
    elif _root_mode() == "sudo":
        base = tmp_path
        cleanup = ["sudo", "-n", "chown", "-R", f"{os.getuid()}:{os.getgid()}", str(base)]
    else:
        raise AssertionError("root_tmp used without @needs_root")
    yield base
    result = subprocess.run(cleanup, capture_output=True, text=True, check=False)
    assert result.returncode == 0, (
        f"fixture cleanup left root-owned files under {base}: {result.stderr!r}"
    )
    if base != tmp_path:
        shutil.rmtree(base)


#-----------------------------------------------------------------------------
# structural policy: the step exists, in the right place, everywhere it matters
#-----------------------------------------------------------------------------
def test_self_hosted_jobs_exist_to_be_checked() -> None:
    """Guards the other tests: a selector that matches nothing proves nothing."""
    jobs = _self_hosted_jobs_with_checkout()
    assert len(jobs) >= 12, f"expected >=12 self-hosted checkout jobs, found {len(jobs)}: {jobs}"


def test_no_self_hosted_runner_variable_escapes_the_selector() -> None:
    """A new `vars.CI_RUNS_ON_*` must not add an uncovered persistent workspace."""
    selected = {(w, j) for w, j, _ in _self_hosted_jobs_with_checkout()}
    for name, doc in _workflow_docs().items():
        for job_name, job in (doc.get("jobs") or {}).items():
            runs_on = str(job.get("runs-on", ""))
            if "vars." not in runs_on:
                continue
            assert SELF_HOSTED_VAR_PREFIX in runs_on, (
                f"{name}:{job_name} selects its runner through {runs_on!r}, which the "
                "hygiene selector does not recognise; widen SELF_HOSTED_VAR_PREFIX"
            )
            steps = job.get("steps") or []
            if _runs_on_non_linux(runs_on):
                continue
            if any(str(s.get("uses", "")).startswith(CHECKOUT_PREFIX) for s in steps):
                assert (name, job_name) in selected, f"{name}:{job_name} checks out uncovered"


def test_only_windows_and_macos_runner_variables_are_exempt() -> None:
    """The non-Linux exemption covers the Mac and Windows variables and nothing Linux."""
    assert _runs_on_persistent_workspace({"runs-on": "${{ vars.CI_RUNS_ON_LINUX }}"})
    assert _runs_on_persistent_workspace({"runs-on": "${{ vars.CI_RUNS_ON_E2E }}"})
    for var in ("CI_RUNS_ON_WINDOWS", "CI_RUNS_ON_MAC_ARM64", "CI_RUNS_ON_MAC_LIGHT"):
        assert not _runs_on_persistent_workspace({"runs-on": f"${{{{ vars.{var} }}}}"}), var


def test_macos_jobs_never_run_as_root() -> None:
    """The exemption rests on this: no macOS job can leave a root-owned tree."""
    for name, doc in _workflow_docs().items():
        for job_name, job in (doc.get("jobs") or {}).items():
            if MACOS_RUNNER_VAR_PREFIX not in str(job.get("runs-on", "")):
                continue
            for step in job.get("steps") or []:
                body = str(step.get("run", ""))
                lines = [ln.split("#", 1)[0] for ln in body.splitlines()]
                assert not any(re.search(r"\bsudo\b", ln) for ln in lines), (
                    f"{name}:{job_name} runs sudo, so its workspace needs the ownership "
                    "reclaim; drop it from the macOS exemption"
                )


@pytest.mark.parametrize(
    ("workflow", "job"),
    [(w, j) for w, j, _ in _self_hosted_jobs_with_checkout()],
)
def test_checkout_is_preceded_by_ownership_reclaim(workflow: str, job: str) -> None:
    steps = next(s for w, j, s in _self_hosted_jobs_with_checkout() if (w, j) == (workflow, job))
    for index, step in enumerate(steps):
        if not str(step.get("uses", "")).startswith(CHECKOUT_PREFIX):
            continue
        assert index > 0, (
            f"{workflow}:{job} checks out as its first step, with no hygiene before it"
        )
        earlier_checkout = any(
            str(s.get("uses", "")).startswith(CHECKOUT_PREFIX) for s in steps[:index]
        )
        if earlier_checkout:
            # A later checkout in the same job (e2e.yml scope re-checks out the
            # merge commit) reuses the workspace the first reclaim already owns.
            assert any(s.get("name") == HYGIENE_NAME for s in steps[:index]), (
                f"{workflow}:{job} step {index} re-checks out with no reclaim earlier in the job"
            )
            continue
        previous = steps[index - 1]
        assert previous.get("name") == HYGIENE_NAME, (
            f"{workflow}:{job} step {index} is checkout but step {index - 1} is "
            f"{previous.get('name') or previous.get('uses')!r}, not {HYGIENE_NAME!r}"
        )


@pytest.mark.parametrize("workflow", sorted({w for w, _, _ in _self_hosted_jobs_with_checkout()}))
def test_self_hosted_workflows_do_not_write_bytecode(workflow: str) -> None:
    env = _workflow_docs()[workflow].get("env") or {}
    assert str(env.get("PYTHONDONTWRITEBYTECODE")) == "1", (
        f"{workflow} must set PYTHONDONTWRITEBYTECODE: '1' at workflow level; got {env!r}"
    )


def test_every_hygiene_step_is_identical() -> None:
    """One mechanical block, so a fix lands everywhere or nowhere."""
    bodies = {
        step["run"]
        for _, _, steps in _self_hosted_jobs_with_checkout()
        for step in steps
        if step.get("name") == HYGIENE_NAME
    }
    assert len(bodies) == 1, f"hygiene step has drifted into {len(bodies)} variants"


#-----------------------------------------------------------------------------
# behavior: run the real script body, not a copy of it
#-----------------------------------------------------------------------------
def test_hygiene_reports_scanned_and_reclaimed_counts(tmp_path: Path) -> None:
    """The log must distinguish "ran and found nothing" from "never ran"."""
    workspace = tmp_path / "ws"
    (workspace / "pkg").mkdir(parents=True)
    (workspace / "pkg" / "mod.py").write_text("x = 1\n")
    result = _run_script(_find_branch_script(), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    # 3 entries: ws, ws/pkg, ws/pkg/mod.py. Already ours, so nothing changes hands.
    assert "[hygiene] scanned=3 reclaimed=0 remaining=0" in result.stdout, result.stdout


def test_hygiene_is_quiet_and_green_when_there_is_no_workspace(tmp_path: Path) -> None:
    result = _run_script(_find_branch_script(), tmp_path / "absent", _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "no workspace yet" in result.stdout, result.stdout


@needs_root
def test_hygiene_reclaims_a_root_owned_tree_the_user_cannot_unlink(root_tmp: Path) -> None:
    """The real repair, with the real precondition planted.

    Without this the suite only proves the step is present. A clean workspace
    passes with or without the fix, which is a check that cannot fail.
    """
    workspace = root_tmp / "ws"
    cache = workspace / ".venv" / "lib" / "python3.11" / "site-packages" / "cffi" / "__pycache__"
    cache.mkdir(parents=True)
    poisoned = cache / "__init__.cpython-311.pyc"
    poisoned.write_bytes(b"fakebytecode")
    (workspace / "kept.py").write_text("y = 2\n")

    _give_root(cache)
    # CONTROL: this is the failure actions/checkout hits. If the unlink
    # succeeds here the fixture is wrong and the rest proves nothing.
    with pytest.raises(PermissionError):
        poisoned.unlink()

    result = _run_script(_hygiene_script(), workspace)
    assert result.returncode == 0, result.stderr
    reclaimed = int(result.stdout.split("reclaimed=")[1].split()[0])
    assert reclaimed >= 2, (
        f"expected the pycache dir and its .pyc reclaimed, got {reclaimed}. "
        f"stdout={result.stdout!r} stderr={result.stderr!r}"
    )
    assert "remaining=0" in result.stdout, result.stdout

    # What checkout does next, and could not do before.
    poisoned.unlink()
    assert not poisoned.exists()


def test_counts_are_not_read_from_chown_verbose_output() -> None:
    """`chown -c` reports on stdout under GNU coreutils and stderr under uutils.

    Counting its lines therefore reads 0 forever on a uutils host, and the log
    would claim the step found nothing while it had just repaired thousands of
    files. Measured Fri 5 Sep 2026: GNU coreutils 9.4 stdout, uutils 0.8.0
    stderr. The counts must come from `find`, whose output stream is not in
    question.
    """
    script = _hygiene_script()
    assert "chown -c" not in script, (
        "hygiene counts must not be derived from `chown -c`; its stream is "
        "implementation-dependent, so the count silently reads 0 on uutils"
    )
    assert "find" in script, "hygiene must count with find"


def test_scan_and_repair_are_bounded_to_one_filesystem() -> None:
    """`chown -R` crosses mount points; this step runs as root, so it must not.

    A stale bind mount beneath the persistent workspace would otherwise let a
    root chown reach the host filesystem. `-xdev` bounds it, and because one
    `find` expression drives both the count and the repair, the number the log
    reports is exactly the set that was acted on.

    `-xdev` is NOT sufficient on its own: a bind mount from elsewhere on the
    same filesystem keeps the same st_dev and is traversed anyway (measured on
    the runner host). test_refuses_to_run_with_a_mount_point_under_the_workspace
    covers the guard that catches that case.
    """
    script = _hygiene_script()
    assert "chown -R" not in script, (
        "`chown -R` traverses mount points; use a find -xdev expression instead"
    )
    finds = [line for line in script.splitlines() if "find " in line]
    assert finds, "hygiene must scan with find"
    for line in finds:
        assert "-xdev" in line, f"find without -xdev can cross a mount point: {line.strip()!r}"
    assert "chown -h" in script, (
        "the repair must use `chown -h` so a symlink out of the tree is not dereferenced"
    )


def _mount_guard_awk() -> str:
    """The guard's awk program, lifted out of the workflow rather than retyped."""
    for line in _hygiene_script().splitlines():
        if "mountinfo" in line and "awk" in line:
            return line.split("'")[1]
    raise AssertionError("hygiene step no longer reads /proc/self/mountinfo")


def test_refuses_to_run_with_a_mount_point_under_the_workspace() -> None:
    """A root recursive chown must never be allowed to cross a mount point.

    Verified on the runner host Fri 5 Sep 2026 for both kinds: a same-filesystem
    bind mount and a cross-filesystem tmpfs. In both, the step exits non-zero
    and the mounted content stays root-owned.
    """
    script = _hygiene_script()
    assert "/proc/self/mountinfo" in script, "hygiene must detect mounts under the workspace"
    guard = script.split("nested=")[1].split("foreign()")[0]
    assert "exit 1" in guard, "a mount under the workspace must fail the step, not be ignored"


@pytest.mark.parametrize(
    ("mount_point", "detected"),
    [
        ("/w/repo/nested", True),
        ("/w/repo/deep/er/still", True),
        ("/w/repo", False),  # the workspace itself is not "under" the workspace
        ("/w/repo-sibling", False),  # prefix match must respect the path separator
        ("/elsewhere", False),
    ],
)
def test_mount_guard_matches_only_paths_under_the_workspace(
    tmp_path: Path, mount_point: str, detected: bool
) -> None:
    """The detection is a prefix test on mountinfo field 5; prove its edges."""
    fixture = tmp_path / "mountinfo"
    fixture.write_text(f"29 1 0:24 / {mount_point} rw,relatime shared:1 - tmpfs tmpfs rw\n")
    result = subprocess.run(
        ["awk", _mount_guard_awk(), str(fixture)],
        env=dict(os.environ, MDT_WS_ESC="/w/repo/"),
        capture_output=True,
        text=True,
        check=True,
    )
    assert bool(result.stdout.strip()) is detected, (
        f"{mount_point!r} detected={bool(result.stdout.strip())}, expected {detected}"
    )


def test_entry_counts_survive_a_newline_in_a_filename(tmp_path: Path) -> None:
    """A newline is legal in a filename, so line counting reports a wrong denominator.

    Counting `find | wc -l` would score the one file below as two entries, and
    the log would then state a denominator that is not the set acted on.
    """
    workspace = tmp_path / "ws"
    (workspace / "pkg").mkdir(parents=True)
    (workspace / "pkg" / "two\nlines.py").write_text("x = 1\n")
    result = _run_script(_find_branch_script(), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    # ws, ws/pkg, ws/pkg/two\nlines.py -> exactly 3 entries, not 4.
    assert "[hygiene] scanned=3 reclaimed=0 remaining=0" in result.stdout, result.stdout


def test_workspace_path_with_a_space_still_scans(tmp_path: Path) -> None:
    """mountinfo escapes space, tab, newline and backslash in field 5.

    Comparing the encoded field against a raw GITHUB_WORKSPACE would miss a
    nested mount under such a path, which is the one case where missing it
    lets a root chown out of the tree.
    """
    workspace = tmp_path / "my work space"
    workspace.mkdir()
    (workspace / "file.py").write_text("x = 1\n")
    result = _run_script(_find_branch_script(), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "[hygiene] scanned=2 reclaimed=0 remaining=0" in result.stdout, result.stdout


def test_mount_guard_compares_against_an_escaped_workspace_path() -> None:
    script = _hygiene_script()
    assert "\\\\040" in script or "\\040" in script, (
        "the workspace path must be escaped the way mountinfo escapes field 5 "
        "before the prefix comparison, or a path with a space misses its mounts"
    )


@pytest.mark.parametrize(
    ("mount_point", "prefix", "detected"),
    [
        # An escaped workspace prefix must match the escaped mountinfo field.
        ("/w/my\\040repo/nested", "/w/my\\040repo/", True),
        ("/w/my\\040repo", "/w/my\\040repo/", False),
        ("/w/my\\040repo-sibling/x", "/w/my\\040repo/", False),
    ],
)
def test_mount_guard_handles_escaped_paths(
    tmp_path: Path, mount_point: str, prefix: str, detected: bool
) -> None:
    fixture = tmp_path / "mountinfo"
    fixture.write_text(f"29 1 0:24 / {mount_point} rw,relatime shared:1 - tmpfs tmpfs rw\n")
    result = subprocess.run(
        ["awk", _mount_guard_awk(), str(fixture)],
        env=dict(os.environ, MDT_WS_ESC=prefix),
        capture_output=True,
        text=True,
        check=True,
    )
    assert bool(result.stdout.strip()) is detected, (
        f"{mount_point!r} vs prefix {prefix!r}: got {result.stdout.strip()!r}"
    )


def test_mount_prefix_is_passed_through_environ_not_dash_v() -> None:
    """`awk -v` processes escape sequences and would undo the escaping.

    Measured: `awk -v p='/w/my\\040repo/'` decodes \\040 back to a space, so the
    prefix no longer matches the encoded mountinfo field and every nested mount
    under a spaced path goes undetected. ENVIRON does no such processing.
    """
    script = _hygiene_script()
    assert "ENVIRON" in script, "the escaped prefix must reach awk through ENVIRON"
    mount_line = next(line for line in script.splitlines() if "mountinfo" in line)
    assert " -v " not in mount_line, (
        f"awk -v re-processes escapes and undoes the mountinfo encoding: {mount_line.strip()!r}"
    )


#-----------------------------------------------------------------------------
# attribution: the log must name the offenders, not just count them
#-----------------------------------------------------------------------------
@needs_root
def test_hygiene_names_the_offending_paths(root_tmp: Path) -> None:
    """A count says the repair happened. Paths say WHO wrote them, and when.

    #1338 could report 957 to 1130 foreign files per runner and still not name
    the writing process, so attribution cost a separate forensic session. The
    owner and the mtime are the two fields that identify it, and both have to
    be printed BEFORE the chown, because the chown destroys the ownership half.
    """
    workspace = root_tmp / "ws"
    cache = workspace / ".venv" / "lib" / "python3.11" / "site-packages" / "numba" / "__pycache__"
    cache.mkdir(parents=True)
    poisoned = cache / "config.cpython-311.pyc"
    poisoned.write_bytes(b"fakebytecode")
    _give_root(cache)
    result = _run_script(_hygiene_script(), workspace)
    assert result.returncode == 0, result.stderr
    out = result.stdout

    assert str(poisoned) in out, f"offending path not named:\n{out}"
    assert "root:root" in out, f"offending owner not named:\n{out}"
    # An mtime, printed as UTC. Not a regex on the whole timestamp: the
    # point is that the field is there and carries the Z, not its value.
    listed = [ln for ln in out.splitlines() if str(poisoned) in ln]
    assert listed, out
    assert "Z " in listed[0], f"offender line carries no UTC mtime: {listed[0]!r}"

    # Ordering is load-bearing: after the chown every entry reads
    # ghrunner:ghrunner, so a listing printed late names no writer.
    assert out.index(str(poisoned)) < out.index("[hygiene] scanned="), (
        f"offenders must be listed before the repair summary:\n{out}"
    )


def test_hygiene_prints_no_offender_listing_for_a_clean_tree(tmp_path: Path) -> None:
    """The control for the test above: a constant string would print anyway.

    Without this, a listing header hard-coded into the step would satisfy the
    attribution test while measuring nothing.
    """
    workspace = tmp_path / "ws"
    (workspace / "pkg").mkdir(parents=True)
    (workspace / "pkg" / "mod.py").write_text("x = 1\n")
    result = _run_script(_find_branch_script(), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "not owned by uid" not in result.stdout, (
        f"clean tree must produce no offender listing:\n{result.stdout}"
    )


@needs_root
def test_offender_listing_is_capped_and_survives_a_long_list(root_tmp: Path) -> None:
    """A poisoned .venv ran to 1130 entries; the log must stay readable.

    This is also the behavioral proof that the listing is not piped into
    `head`: under `set -o pipefail` a SIGPIPE'd `find` would fail the step, so
    a green return here is what says the listing goes through a file.
    """
    workspace = root_tmp / "ws"
    pkg = workspace / ".venv" / "lib" / "python3.11" / "site-packages" / "scipy"
    pkg.mkdir(parents=True)
    for i in range(30):
        (pkg / f"mod{i}.pyc").write_bytes(b"x")
    _give_root(pkg)
    result = _run_script(_hygiene_script(), workspace)
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "remaining=0" in out, out
    named = [ln for ln in out.splitlines() if "/site-packages/scipy/mod" in ln]
    assert len(named) <= 20, f"listing not capped, {len(named)} lines printed"
    assert "more" in out, f"suppressed entries must be counted, not dropped:\n{out}"


def test_offender_mtimes_are_utc_via_env_not_sudo() -> None:
    """`sudo TZ=UTC find` is REFUSED, so the timezone has to arrive through env.

    sudoers on agentbox is `Defaults env_reset` with no `env_keep` and no
    SETENV tag for this user (read Sun 6 Sep 2026), so `sudo VAR=x cmd` is
    rejected outright and an inherited TZ never crosses the boundary. `sudo
    env TZ=UTC find` always works because `env` is just a command. An mtime
    printed in local time under a `Z` suffix is a lie, and one that reads as
    diligence.
    """
    script = _hygiene_script()
    assert "sudo env TZ=UTC find" in script, (
        "offender mtimes must be printed under an explicit UTC timezone"
    )
    assert "sudo TZ=UTC" not in script, (
        "`sudo TZ=UTC` is refused by this sudoers policy; pass TZ through `env`"
    )


#-----------------------------------------------------------------------------
# precondition: no root process holds the persistent workspace as its cwd
#-----------------------------------------------------------------------------
def test_root_package_installs_do_not_run_in_the_workspace() -> None:
    """A `run:` step's cwd is GITHUB_WORKSPACE, and these steps become root.

    Caught live on agentbox Sun 6 Sep 2026 (pid 1226650: `sudo sh -c apt-get
    ...`, cwd `/opt/actions-runner-10/_work/music-dj-tools/music-dj-tools`).
    apt itself provably writes nothing there -- reinstalling a python3 package
    inside a workspace-shaped tree, py3compile triggers included, left zero
    foreign entries -- so this is prophylaxis rather than the repair path. It
    is deliberately NOT claimed as an invariant: Playwright's own `install
    --with-deps` shells out to sudo apt with the frontend directory as cwd and
    accepts no such flag, which is why the hygiene step stays the backstop.
    """
    offenders = []
    for path in sorted(WORKFLOW_DIR.glob("*.yml")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            code = line.split("#", 1)[0].strip()
            if code.startswith("echo ") or "::error::" in code:
                continue  # an operator instruction printed in a message, not a command
            if re.search(r"\bsudo\b.*apt-get|apt-get.*\bsudo\b", code):
                offenders.append(f"{path.name}:{lineno}: {line.strip()}")
    assert not offenders, (
        "root package installs go through scripts/ci_apt_install.sh, which runs from / "
        "(and through the fleet's scoped apt helper where it is installed):\n" + "\n".join(offenders)
    )
    wrapper = (WORKFLOW_DIR.parents[1] / "scripts" / "ci_apt_install.sh").read_text()
    assert "sudo env -C / sh -c 'apt-get update" in wrapper, (
        "if the wrapper's raw apt branch stops running from / then the workspace is root's cwd again"
    )


def test_root_package_install_sites_exist_to_be_checked() -> None:
    """Guards the test above: a selector matching nothing proves nothing."""
    sites = [
        line
        for path in WORKFLOW_DIR.glob("*.yml")
        for line in path.read_text().splitlines()
        if "ci_host_lock.sh packages scripts/ci_apt_install.sh " in line
    ]
    assert len(sites) >= 8, f"expected the known root apt sites, found {len(sites)}"


#-----------------------------------------------------------------------------
# stale git locks: a checkout killed by a cancelled run must not brick the runner
#-----------------------------------------------------------------------------
STALE_LOCK_MARKER = "stale git locks removed="
LINUX_ONLY = pytest.mark.skipif(sys.platform != "linux", reason="needs pgrep and /proc")


def _workspace_with_stale_locks(tmp_path: Path) -> Path:
    """A git workspace holding the two locks a killed fetch and a killed checkout leave."""
    ws = (tmp_path / "ws").resolve()
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    (ws / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True)
    for rel in ("refs/remotes/origin/main.lock", "index.lock"):
        (ws / ".git" / rel).write_text("")
    return ws


def test_every_hygiene_step_clears_stale_git_locks() -> None:
    hygiene = [
        (w, j, str(s.get("run", "")))
        for w, j, steps in _self_hosted_jobs_with_checkout()
        for s in steps
        if s.get("name") == HYGIENE_NAME
    ]
    assert len(hygiene) >= 12, f"expected >=12 hygiene steps, found {len(hygiene)}"
    missing = [f"{w}:{j}" for w, j, run in hygiene if STALE_LOCK_MARKER not in run]
    assert not missing, "hygiene steps that leave a killed checkout's git locks behind:\n" + "\n".join(missing)


@LINUX_ONLY
def test_hygiene_clears_the_locks_a_killed_checkout_leaves(tmp_path: Path) -> None:
    ws = _workspace_with_stale_locks(tmp_path)
    proc = _run_script(_find_branch_script(), ws, _sudo_shim(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"[hygiene] {STALE_LOCK_MARKER}2" in proc.stdout, proc.stdout
    assert not list((ws / ".git").rglob("*.lock"))


@LINUX_ONLY
def test_hygiene_reports_zero_for_a_workspace_with_no_locks(tmp_path: Path) -> None:
    ws = (tmp_path / "ws").resolve()
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    proc = _run_script(_find_branch_script(), ws, _sudo_shim(tmp_path))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"[hygiene] {STALE_LOCK_MARKER}0" in proc.stdout, proc.stdout


@LINUX_ONLY
def test_hygiene_leaves_the_locks_of_a_git_still_running_in_the_workspace(tmp_path: Path) -> None:
    """The overshoot: deleting a LIVE git's lock would corrupt the ref it is writing."""
    ws = _workspace_with_stale_locks(tmp_path)
    holder = subprocess.Popen(
        ["git", "cat-file", "--batch"], cwd=ws, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
    )
    try:
        proc = _run_script(_find_branch_script(), ws, _sudo_shim(tmp_path))
    finally:
        holder.kill()
        holder.wait()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "leaving its locks" in proc.stdout, proc.stdout
    assert (ws / ".git" / "index.lock").exists()


#-----------------------------------------------------------------------------
# fleet hosts (fleet-af #742): sudo allows the ci-workspace-own helper, not find or chown
#-----------------------------------------------------------------------------
def _fake_helper(tmp_path: Path, foreign_before: int) -> tuple[str, Path]:
    """A stand-in for ci-workspace-own that logs each call and models one repair."""
    log = tmp_path / "helper.log"
    fake = tmp_path / "ci-workspace-own"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$1 $2" >>"{log}"\n'
        'case "$1" in\n'
        "  count) echo 7 ;;\n"
        f'  foreign) if [ -e "{log}.fixed" ]; then echo 0; else echo {foreign_before}; fi ;;\n'
        "  list) echo '  root:root 2026-10-16T07:00:00Z '\"$2/planted\" ;;\n"
        f'  reclaim) touch "{log}.fixed"; echo {foreign_before} ;;\n'
        "  *) exit 2 ;;\n"
        "esac\n"
    )
    fake.chmod(0o755)
    return str(fake), log


def test_helper_branch_scans_and_repairs_only_through_the_helper(tmp_path: Path) -> None:
    """With the helper installed every count, listing and repair goes through it."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    fake, log = _fake_helper(tmp_path, foreign_before=2)
    result = _run_script(_find_branch_script(fake), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "[hygiene] scanned=7 reclaimed=2 remaining=0" in result.stdout, result.stdout
    assert f"root:root 2026-10-16T07:00:00Z {workspace}/planted" in result.stdout, result.stdout
    calls = log.read_text().split("\n")
    assert [c.split()[0] for c in calls if c] == ["count", "foreign", "list", "reclaim", "foreign"], (
        f"if the helper branch skips a verb or reaches root another way then broken: {calls}"
    )
    assert all(c.endswith(str(workspace)) for c in calls if c), calls


def test_helper_branch_on_a_clean_tree_lists_and_repairs_nothing(tmp_path: Path) -> None:
    """The control for the test above: a clean tree must not call list or reclaim."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    fake, log = _fake_helper(tmp_path, foreign_before=0)
    result = _run_script(_find_branch_script(fake), workspace, _sudo_shim(tmp_path))
    assert result.returncode == 0, result.stderr
    assert "[hygiene] scanned=7 reclaimed=0 remaining=0" in result.stdout, result.stdout
    assert [c.split()[0] for c in log.read_text().split("\n") if c] == ["count", "foreign", "foreign"]


def test_helper_branch_runs_no_other_root_command() -> None:
    """Scoped sudo on the fleet hosts refuses raw find and chown, so that branch must not use them."""
    script = _hygiene_script()
    helper_branch = script.split(f"if [ -x {OWN_HELPER} ]; then")[1].split("\nelse\n")[0]
    sudo_lines = [ln.strip() for ln in helper_branch.splitlines() if re.search(r"\bsudo\b", ln)]
    assert sudo_lines == [f'own() {{ sudo -n {OWN_HELPER} "$1" "$ws"; }}'], sudo_lines
