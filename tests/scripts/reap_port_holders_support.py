"""Shared helpers and fixtures for the scripts/ci_reap_port_holders.sh tests.

Moved verbatim from test_ci_reap_port_holders.py (issue #11065 split) and
imported by it and test_ci_reap_port_holders_wait.py.

Linux only: the script reads ``ss`` and ``/proc``. On CI it runs inside a job,
so every process here has a Runner.Worker ancestor; the tests override the
live-ancestor marker to exercise both branches from one process tree. CI
provenance is a cwd under a ``_work`` tree, so holders are started with an
explicit cwd: ``work_cwd`` for provenance, ``no_work_cwd`` for its absence.
``no_work_cwd`` deliberately does NOT use pytest's own ``tmp_path``: ADR-0029
puts CI's --basetemp under ``$RUNNER_TEMP``, which on a self-hosted runner is
itself under that runner's ``_work`` tree, so ``tmp_path`` is no longer a
reliable stand-in for "outside every _work tree" there.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "ci_reap_port_holders.sh"
ORPHAN = "no-such-ancestor-marker"
# Outside every runner _work tree on every Linux host, whatever TMPDIR says.
NO_WORK_PARENT = "/tmp"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(port: int, cwd: Path, *, ignore_term: bool = False) -> subprocess.Popen:
    code = "import http.server, signal, sys\n"
    if ignore_term:
        code += "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    code += (
        "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])),"
        " http.server.SimpleHTTPRequestHandler).serve_forever()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", code, str(port)],
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return proc
        time.sleep(0.1)
    proc.kill()
    raise AssertionError(f"server never bound {port}")


def _invisible_owner_ss(tmp_path: Path) -> Path:
    """A real ``ss`` with the per-socket owner list removed.

    Unprivileged ``ss -p`` prints a listener owned by ANOTHER uid without its
    pid, which is the shape of the collision in issue #1613. One uid cannot
    create that shape, so this wrapper reproduces the visibility restriction
    over a genuinely held port while leaving everything else (the port, the
    holder, the wait) real.
    """
    real_ss = shutil.which("ss")
    assert real_ss, "ss is required for this suite"
    wrapper = tmp_path / "ss-no-owner"
    wrapper.write_text(
        f"#!/usr/bin/env bash\nexec {real_ss} \"$@\" | sed 's/ users:(.*//'\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


def _run(
    *args: str,
    live_re: str,
    release_wait_s: str = "30",
    foreign_wait_s: str = "1",
    registry_dir: Path | None = None,
    ss_bin: Path | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(SCRIPT), *args],
        env={
            **os.environ,
            "MDT_CI_LIVE_ANCESTOR_RE": live_re,
            "MDT_CI_REAP_RELEASE_WAIT_S": release_wait_s,
            "MDT_CI_REAP_FOREIGN_WAIT_S": foreign_wait_s,
            "MDT_CI_PORT_OWNER_REGISTRY_DIR": str(registry_dir) if registry_dir else "/nonexistent",
            **({"MDT_CI_REAP_SS": str(ss_bin)} if ss_bin else {}),
            **(dict(extra_env) if extra_env else {}),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.fixture
def work_cwd(tmp_path: Path) -> Path:
    cwd = tmp_path / "_work" / "repo"
    cwd.mkdir(parents=True)
    return cwd


@pytest.fixture
def no_work_cwd() -> Path:
    """A cwd guaranteed to sit outside every ``_work`` tree, independent of
    where --basetemp (and so pytest's own ``tmp_path``) lands. See the module
    docstring: on a self-hosted runner ``tmp_path`` no longer guarantees this
    since ADR-0029 moved --basetemp under $RUNNER_TEMP. The dir is pinned to
    /tmp rather than ``tempfile``'s default, because CI also sets TMPDIR to
    ``runner.temp`` (ADR-NEW-ci-test-scratch-on-tmpfs), which is under
    ``_work`` too. The assert makes a future move under ``_work`` fail here,
    naming the premise, instead of as a reap verdict."""
    cwd = Path(tempfile.mkdtemp(prefix="mdt-no-work-cwd-", dir=NO_WORK_PARENT))
    assert "/_work/" not in f"{cwd}/", f"no_work_cwd premise broken: {cwd} is under a _work tree"
    try:
        yield cwd
    finally:
        shutil.rmtree(cwd, ignore_errors=True)


def _canned_ss(tmp_path: Path, local_address: str) -> Path:
    """An ``ss`` that reports ONE ownerless listener at ``local_address``.

    The owner list is absent, as for another uid's socket (root's tailscaled on
    agbox3-7). The address is one this test process could not bind itself,
    such as a host's Tailscale IPv6, so the line is canned rather than real.
    """
    fake = tmp_path / "ss-canned"
    fake.write_text(
        f"#!/usr/bin/env bash\necho 'LISTEN 0      4096   {local_address} [::]:*'\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake
