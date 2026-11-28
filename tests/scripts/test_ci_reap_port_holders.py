"""scripts/ci_reap_port_holders.sh frees a fixed port of an orphaned CI server.

Linux only: the script reads ``ss`` and ``/proc``. On CI it runs inside a job,
so every process here has a Runner.Worker ancestor; the tests override the
live-ancestor marker to exercise both branches from one process tree. CI
provenance is a cwd under a ``_work`` tree, so holders are started with an
explicit cwd: ``work_cwd`` for provenance, ``no_work_cwd`` for its absence.
``no_work_cwd`` deliberately does NOT use pytest's own ``tmp_path``: ADR-0029
puts CI's --basetemp under ``$RUNNER_TEMP``, which on a self-hosted runner is
itself under that runner's ``_work`` tree, so ``tmp_path`` is no longer a
reliable stand-in for "outside every _work tree" there.

Regression lines:
  - if an orphan holder with CI provenance is still alive after the script
    then broken
  - if a holder under a live job, or one without CI provenance, is signalled
    then broken
  - if a holder without CI provenance does not fail the step then broken
  - if a holder that ignores SIGTERM survives then broken
  - if the trailing command does not run once the ports are clear, or runs
    when they are not, then broken
  - if no port is given then the script must fail rather than reap nothing
  - if a holder without CI provenance releases during the foreign-holder
    wait and the step still fails then broken (issue #1613)
  - if a port-ownership registry marker exists but is never surfaced in the
    no-CI-provenance message then broken (issue #1613)
  - if a listener on a non-loopback, non-wildcard address (a host's
    Tailscale IP) is waited on or fails the step then broken, and if an
    unseeable loopback or wildcard holder stops failing it then broken
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.scripts.reap_port_holders_support import (  # noqa: F401  (re-exports)
    NO_WORK_PARENT,
    ORPHAN,
    REPO_ROOT,
    SCRIPT,
    _canned_ss,
    _free_port,
    _invisible_owner_ss,
    _run,
    _serve,
)

# The work_cwd / no_work_cwd fixtures load as a plugin: imported by name they
# collide (F811) with the same-named test parameters.
pytest_plugins = ["tests.scripts.reap_port_holders_support"]
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads ss and /proc")


def test_an_orphaned_ci_holder_is_terminated_and_named(work_cwd: Path) -> None:
    """if an orphan holder with CI provenance is still alive after the script then broken"""
    port = _free_port()
    proc = _serve(port, work_cwd)
    try:
        result = _run(str(port), live_re=ORPHAN)
        assert result.returncode == 0, result.stderr
        assert f"port {port} is held" in result.stdout
        assert f"pid={proc.pid}" in result.stdout
        assert proc.wait(timeout=10) == -signal.SIGTERM
    finally:
        proc.kill()


def test_a_holder_that_ignores_sigterm_is_killed(work_cwd: Path) -> None:
    """if a holder that ignores SIGTERM survives then broken"""
    port = _free_port()
    proc = _serve(port, work_cwd, ignore_term=True)
    try:
        result = _run(str(port), live_re=ORPHAN)
        assert result.returncode == 0, result.stderr
        assert "ignored SIGTERM" in result.stdout
        assert proc.wait(timeout=10) == -signal.SIGKILL
    finally:
        proc.kill()


def test_a_holder_under_a_live_job_is_left_alone(work_cwd: Path) -> None:
    """if a live job's holder is signalled then broken"""
    port = _free_port()
    proc = _serve(port, work_cwd)
    try:
        # This test process stands in for the worker: it is in the holder's ancestry.
        result = _run(str(port), live_re=f"pytest|{os.path.basename(sys.executable)}", release_wait_s="2")
        assert result.returncode == 0, result.stderr
        assert "waiting up to 2s" in result.stdout and "left alone" in result.stdout
        time.sleep(1)
        assert proc.poll() is None, "live holder was killed"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_live_holder_mid_teardown_is_waited_for_not_reported(work_cwd: Path) -> None:
    """if the previous job's server releasing the port a few seconds late trips the reaper
    then broken"""
    port = _free_port()
    proc = _serve(port, work_cwd)
    try:
        # Release the port 2 s after the reaper starts looking, as an engine
        # teardown does; the reaper must wait, see it freed, and run the command.
        import threading

        threading.Timer(2.0, proc.kill).start()
        result = _run(
            str(port),
            "--",
            "echo",
            "suite-ran",
            live_re=f"pytest|{os.path.basename(sys.executable)}",
            release_wait_s="15",
        )
        assert result.returncode == 0, result.stderr
        assert "released after" in result.stdout, result.stdout
        assert result.stdout.rstrip().endswith("suite-ran")
        assert "[ERROR]" not in result.stderr
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_holder_without_ci_provenance_fails_and_is_not_signalled(no_work_cwd: Path) -> None:
    """if a holder outside every _work tree is signalled, or does not fail the step, then broken"""
    port = _free_port()
    proc = _serve(port, no_work_cwd)
    try:
        result = _run(str(port), live_re=ORPHAN)
        assert result.returncode == 1
        assert "no CI provenance" in result.stderr and f"pid {proc.pid}" in result.stderr
        time.sleep(1)
        assert proc.poll() is None, "a holder without provenance was killed"
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_the_trailing_command_runs_only_once_ports_are_clear(work_cwd: Path, no_work_cwd: Path) -> None:
    """if the command runs against a held port, or not at all on a clear one, then broken"""
    port = _free_port()
    proc = _serve(port, work_cwd)
    try:
        result = _run(str(port), "--", "echo", "suite-ran", live_re=ORPHAN)
        assert result.returncode == 0, result.stderr
        assert result.stdout.rstrip().endswith("suite-ran")
        assert result.stdout.index("terminating") < result.stdout.index("suite-ran")
    finally:
        proc.kill()
    blocked = _serve(port, no_work_cwd)
    try:
        result = _run(str(port), "--", "echo", "suite-ran", live_re=ORPHAN)
        assert result.returncode == 1 and "suite-ran" not in result.stdout
    finally:
        blocked.kill()
        blocked.wait(timeout=10)


def test_a_free_port_is_quiet_and_runs_the_command() -> None:
    result = _run(str(_free_port()), "--", "echo", "suite-ran", live_re="Runner\\.Worker")
    assert result.returncode == 0 and result.stdout == "suite-ran\n"


@pytest.mark.parametrize("address", ["[fd7a:115c:a1e0::d328:7f08]", "192.0.2.10", "[fe80::1%eth0]"])
def test_a_listener_on_a_non_loopback_address_is_quiet_and_runs_the_command(tmp_path: Path, address: str) -> None:
    """if a listener on a non-loopback, non-wildcard address (a host's
    Tailscale IP) is waited on or fails the step then broken"""
    port = _free_port()
    result = _run(
        str(port),
        "--",
        "echo",
        "suite-ran",
        live_re=ORPHAN,
        foreign_wait_s="1",
        ss_bin=_canned_ss(tmp_path, f"{address}:{port}"),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == "suite-ran\n", result.stdout
    assert result.stderr == "", result.stderr


@pytest.mark.parametrize(
    "address", ["127.0.0.1", "127.0.0.53%lo", "[::1]", "0.0.0.0", "[::]", "*", "[::ffff:127.0.0.1]"]
)
def test_a_foreign_listener_on_loopback_or_wildcard_still_fails(tmp_path: Path, address: str) -> None:
    """CONTROL: if an unseeable holder on loopback or the wildcard stops
    failing the step once non-loopback listeners are ignored then broken"""
    port = _free_port()
    result = _run(
        str(port),
        "--",
        "echo",
        "suite-ran",
        live_re=ORPHAN,
        foreign_wait_s="1",
        ss_bin=_canned_ss(tmp_path, f"{address}:{port}"),
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "suite-ran" not in result.stdout
    assert "cannot see" in result.stderr, result.stderr


def test_no_ports_is_a_usage_error() -> None:
    """if no port is given then the script must fail loud"""
    result = subprocess.run([str(SCRIPT), "--", "echo", "x"], capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 2 and "usage" in result.stderr


def test_a_port_still_held_by_a_stranger_after_the_wait_fails_before_the_command(
    no_work_cwd: Path,
) -> None:
    """[if] the release wait expires on a foreign holder and the command still runs [then] fail,
    [else stop]."""
    port = _free_port()
    proc = _serve(port, no_work_cwd)  # no CI provenance, and no live-job ancestor
    try:
        result = _run(str(port), "--", "echo", "suite-ran", live_re=ORPHAN, release_wait_s="1")
        assert result.returncode == 1 and "suite-ran" not in result.stdout
        assert "no CI provenance" in result.stderr
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_holder_that_vanishes_before_its_identity_is_read_does_not_abort(
    work_cwd: Path,
) -> None:
    """[if] a pid gone before its /proc entry is read aborts the reaper [then] fail, [else stop]."""
    port = _free_port()
    proc = _serve(port, work_cwd)
    try:
        # Kill it the instant the reaper starts: the listing may still name the
        # pid while /proc has already lost it.
        import threading

        threading.Timer(0.05, proc.kill).start()
        result = _run(str(port), "--", "echo", "suite-ran", live_re=ORPHAN, release_wait_s="10")
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.rstrip().endswith("suite-ran"), result.stdout
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_foreign_holder_that_releases_during_the_wait_still_runs_the_command(
    no_work_cwd: Path,
) -> None:
    """if a holder without CI provenance releases during the foreign-holder
    wait and the step still fails then broken (issue #1613)"""
    port = _free_port()
    proc = _serve(port, no_work_cwd)  # no CI provenance, and no live-job ancestor
    try:
        import threading

        threading.Timer(1.0, proc.kill).start()
        result = _run(str(port), "--", "echo", "suite-ran", live_re=ORPHAN, foreign_wait_s="10")
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.rstrip().endswith("suite-ran"), result.stdout
        assert "[ERROR]" not in result.stderr, result.stderr
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_registry_ownership_marker_is_named_in_the_no_ci_provenance_message(
    tmp_path: Path, no_work_cwd: Path
) -> None:
    """if a port-ownership registry marker exists but is never surfaced in the
    no-CI-provenance message then broken (issue #1613)"""
    port = _free_port()
    proc = _serve(port, no_work_cwd)
    registry_dir = tmp_path / "registry"
    registry_dir.mkdir()
    marker = registry_dir / f"{port}-{os.getuid()}.owner"
    marker.write_text("worktree=/home/dev/code/music-dj-tools-wt-demo-1613\nclaimed_at=2026-09-10T00:00:00+00:00\n")
    try:
        result = _run(str(port), live_re=ORPHAN, foreign_wait_s="1", registry_dir=registry_dir)
        assert result.returncode == 1
        assert "music-dj-tools-wt-demo-1613" in result.stdout, result.stdout
        assert "music-dj-tools-wt-demo-1613" in result.stderr, result.stderr
    finally:
        proc.kill()
        proc.wait(timeout=10)
