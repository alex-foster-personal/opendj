"""Shared helpers for JIT warm-up cold-cache acceptance tests."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

from tests.platform_capabilities import posix_permission_denial_supported

REPO_ROOT = Path(__file__).resolve().parents[2]

_CAN_TEST_PERMISSION_DENIAL = posix_permission_denial_supported(os.name, getattr(os, "geteuid", None))


def _stamp_vouches_via_subprocess(roots: tuple[Path, ...], env: dict[str, str]) -> bool:
    """Run ``stamp_vouches_for`` in a fresh process against an explicit env.

    Keeps ``MDT_NUMBA_WARMUP_DIR`` out of THIS process's environment (issue
    #1572 review: monkeypatching the process env is prohibited by AGENTS.md),
    so every bit of evidence for the vouch check comes from the real
    production path, exactly like the warm-up subprocess beside it.
    """
    driver = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {str(REPO_ROOT)!r})
        from pathlib import Path
        from apps.analysis.jit_warmup import stamp_vouches_for
        roots = tuple(Path(p) for p in {[str(r) for r in roots]!r})
        print(stamp_vouches_for(roots))
        """
    )
    proc = subprocess.run(
        [sys.executable, "-c", driver],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout
    return proc.stdout.strip().splitlines()[-1] == "True"
