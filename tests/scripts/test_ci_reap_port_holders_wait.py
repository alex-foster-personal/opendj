"""scripts/ci_reap_port_holders.sh: the cross-uid and bounded foreign-holder wait paths.

Split from test_ci_reap_port_holders.py (issue #11065); shared helpers and
fixtures live in reap_port_holders_support.py.

Regression lines:
  - if a cross-uid holder whose pid `ss` cannot report is failed instead of
    waited for, or fails the step after releasing during that wait, then
    broken (issue #1613)
  - if a foreign holder that never releases is waited for twice, or a holder
    freed in the wait's final second does not run the command, then broken
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.scripts.reap_port_holders_support import (
    ORPHAN,
    SCRIPT,
    _free_port,
    _invisible_owner_ss,
    _run,
    _serve,
)

# The work_cwd / no_work_cwd fixtures load as a plugin: imported by name they
# collide (F811) with the same-named test parameters.
pytest_plugins = ["tests.scripts.reap_port_holders_support"]
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads ss and /proc")


@pytest.mark.requirement("INFRA-08")
def test_a_cross_uid_holder_is_waited_for_before_the_step_fails(tmp_path: Path) -> None:
    """[if] another uid holds the port [then] the step waits before failing, [else stop].

    CONTROL: if a holder whose pid `ss` cannot report fails the step the
    moment it is seen, instead of after the bounded foreign-holder wait, then
    the retry path of issue #1613 is unreachable for the collision it exists
    for."""
    port = _free_port()
    proc = _serve(port, tmp_path)  # real holder; only its pid is hidden
    try:
        result = _run(
            str(port),
            live_re=ORPHAN,
            foreign_wait_s="1",
            ss_bin=_invisible_owner_ss(tmp_path),
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert "cannot see" in result.stderr, result.stderr
        assert "waiting up to" in result.stdout, result.stdout
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=10)


@pytest.mark.requirement("INFRA-08")
def test_a_holder_released_during_the_final_second_of_the_wait_runs_the_command(
    tmp_path: Path,
) -> None:
    """[if] holder frees port in the wait's last second [then] deadline probe runs cmd, [else stop]."""
    port = _free_port()
    sentinel = tmp_path / "held"
    sentinel.write_text("hold", encoding="utf-8")
    fake_ss = tmp_path / "ss-held-until-sentinel-gone"
    fake_ss.write_text(
        f"""#!/usr/bin/env bash
if [ -f {sentinel!s} ]; then
  echo 'LISTEN 0      4096   127.0.0.1:{port} 0.0.0.0:*'
fi
""",
        encoding="utf-8",
    )
    fake_ss.chmod(0o755)
    real_sleep = shutil.which("sleep")
    assert real_sleep
    sleep_dir = tmp_path / "bin"
    sleep_dir.mkdir()
    shim = sleep_dir / "sleep"
    shim.write_text(
        f'#!/usr/bin/env bash\nrm -f {sentinel!s}\nexec {real_sleep} "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    result = _run(
        str(port),
        "--",
        "echo",
        "suite-ran",
        live_re=ORPHAN,
        foreign_wait_s="1",
        ss_bin=fake_ss,
        extra_env={"PATH": f"{sleep_dir}{os.pathsep}{os.environ['PATH']}"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.rstrip().endswith("suite-ran"), result.stdout
    assert "released after 1s" in result.stdout, result.stdout
    assert "[ERROR]" not in result.stderr, result.stderr


@pytest.mark.requirement("INFRA-08")
def test_two_foreign_pids_on_one_port_spend_one_bounded_wait(tmp_path: Path, no_work_cwd: Path) -> None:
    """[if] two foreign pids share one port [then] one bounded wait is spent, [else stop]."""
    port = _free_port()
    real_sleep = shutil.which("sleep")
    assert real_sleep
    a = subprocess.Popen([real_sleep, "300"], cwd=no_work_cwd)
    b = subprocess.Popen([real_sleep, "300"], cwd=no_work_cwd)
    fake_ss = tmp_path / "ss-two-sleep-holders"
    fake_ss.write_text(
        f"""#!/usr/bin/env bash
echo 'LISTEN 0      4096   127.0.0.1:{port} 0.0.0.0:* users:(("sleep",pid={a.pid},fd=3),("sleep",pid={b.pid},fd=3))'
""",
        encoding="utf-8",
    )
    fake_ss.chmod(0o755)
    try:
        result = _run(
            str(port),
            live_re=ORPHAN,
            foreign_wait_s="1",
            ss_bin=fake_ss,
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout.count("waiting up to") == 1, result.stdout
        assert f"pid={a.pid}" in result.stderr or f"pid={a.pid}" in result.stdout
        assert f"pid={b.pid}" in result.stderr or f"pid={b.pid}" in result.stdout
        assert "after the foreign-holder wait" in result.stderr, result.stderr
        assert a.poll() is None and b.poll() is None
    finally:
        for proc in (a, b):
            proc.kill()
            proc.wait(timeout=10)


def test_a_foreign_holder_is_waited_for_only_once(tmp_path: Path) -> None:
    """if a foreign holder that never releases is waited for in the first pass
    AND again in the final pass then broken -- the verdict is already a
    failure, so the second full wait only holds the host lock longer to reach
    the same answer (issue #1613)"""
    port = _free_port()
    proc = _serve(port, tmp_path)
    try:
        result = _run(
            str(port),
            live_re=ORPHAN,
            foreign_wait_s="1",
            ss_bin=_invisible_owner_ss(tmp_path),
        )
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stdout.count("waiting up to") == 1, result.stdout
        assert "after the foreign-holder wait" in result.stderr, result.stderr
        assert proc.poll() is None
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_the_cross_uid_path_runs_under_a_real_second_uid_when_one_is_available(
    tmp_path: Path,
) -> None:
    """if this box can run the reaper as a second uid, the port must be seen
    and waited for across the real uid boundary (issue #1613).

    SKIPPED, never passed, where that capability is absent: the collision this
    exercises needs two uids, and a same-uid substitute is not evidence about
    the boundary. unprivileged `ss` already omits another uid's pid, and
    unprivileged /proc and the marker directory's ownership are what the
    change is for.
    """
    if not shutil.which("setpriv"):
        pytest.skip("capability unavailable: setpriv is not installed")
    if os.geteuid() != 0:
        pytest.skip(
            "capability unavailable: reaching a second uid needs root (this test "
            f"runs as uid {os.geteuid()}), so the cross-uid boundary is not exercised here"
        )
    closed_dirs = [str(d) for d in SCRIPT.parents if not d.stat().st_mode & 0o001]
    if closed_dirs:
        pytest.skip(
            "capability unavailable: uid 65534 cannot traverse "
            f"{closed_dirs[0]} to reach the script, so the cross-uid boundary is not exercised here"
        )
    port = _free_port()
    proc = _serve(port, tmp_path)
    try:
        import threading

        threading.Timer(1.0, proc.kill).start()
        result = subprocess.run(
            [
                "setpriv",
                "--reuid=65534",
                "--regid=65534",
                "--clear-groups",
                str(SCRIPT),
                str(port),
                "--",
                "echo",
                "suite-ran",
            ],
            env={
                **os.environ,
                "MDT_CI_LIVE_ANCESTOR_RE": ORPHAN,
                "MDT_CI_REAP_RELEASE_WAIT_S": "30",
                "MDT_CI_REAP_FOREIGN_WAIT_S": "10",
                "MDT_CI_PORT_OWNER_REGISTRY_DIR": str(tmp_path / "owners"),
            },
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.rstrip().endswith("suite-ran"), result.stdout
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_cross_uid_holder_that_releases_during_the_wait_runs_the_command(
    tmp_path: Path,
) -> None:
    """if a cross-uid holder whose pid `ss` cannot report releases during the
    foreign-holder wait and the step still fails then broken (issue #1613)"""
    port = _free_port()
    proc = _serve(port, tmp_path)
    try:
        import threading

        threading.Timer(1.0, proc.kill).start()
        result = _run(
            str(port),
            "--",
            "echo",
            "suite-ran",
            live_re=ORPHAN,
            foreign_wait_s="10",
            ss_bin=_invisible_owner_ss(tmp_path),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert result.stdout.rstrip().endswith("suite-ran"), result.stdout
        assert "[ERROR]" not in result.stderr, result.stderr
    finally:
        proc.kill()
        proc.wait(timeout=10)
