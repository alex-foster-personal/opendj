"""PERF-UI-06: performance-topbar-responsive.spec.ts stays on a required e2e gate step.

Issue #5992: the spec exercised top-bar crush regressions only when an agent
ran it by hand. A dedicated performance-config step in e2e.yml's gate job owns
it on every full-tier run.

Regression lines:
  - [if] e2e.yml drops the topbar spec or step [then] regressions ship unseen, [else stop].
  - [if] the spec header claims a required gate the workflow does not provide [then] fail.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E = REPO_ROOT / ".github" / "workflows" / "e2e.yml"
TOPBAR_SPEC = REPO_ROOT / "apps/webui/frontend/tests/e2e/performance-topbar-responsive.spec.ts"
TOPBAR_SPEC_BASENAME = "performance-topbar-responsive.spec.ts"
STEP_NAME = "Top bar responsive widths gate (PERF-UI-06) - performance config"
TIER_CONDITION = "needs.scope.outputs.e2e_tier != 'smoke'"
LOCK_NAME = "performance-headphone-gate"
PORTS = frozenset({"5273", "8686"})
LOCK_NAME_RE = re.compile(r"scripts/ci_host_lock\.sh\"?\s+([\w-]+)")
REAP_PORTS_RE = re.compile(r"scripts/ci_reap_port_holders\.sh\"?((?:\s+\d{4,5})+)\s+--\s")
SUITE_RE = re.compile(r"(?:pnpm|\"\$PNPM\")\s+exec playwright test")


def _gate_step(name: str) -> dict:
    doc = yaml.safe_load(E2E.read_text(encoding="utf-8"))
    matches = [step for step in doc["jobs"]["gate"]["steps"] if step.get("name") == name]
    assert len(matches) == 1, f"expected one gate step named {name!r}, got {len(matches)}"
    return matches[0]


@pytest.mark.requirement("PERF-UI-06")
def test_the_spec_header_names_the_required_e2e_gate_issue() -> None:
    """[if] the spec header drops the required-gate claim [then] agents miss CI, [else stop]."""
    first = TOPBAR_SPEC.read_text(encoding="utf-8").splitlines()[0]
    assert "PERF-UI-06" in first
    assert "runs in the required e2e" in first
    assert "gate" in first
    assert "e2e.yml" in first
    assert "#5992" in first


@pytest.mark.requirement("PERF-UI-06")
def test_e2e_yml_runs_topbar_responsive_on_its_own_performance_config_step() -> None:
    """[if] the gate step is missing or does not invoke the spec [then] CI skips it, [else stop]."""
    step = _gate_step(STEP_NAME)
    run = step["run"]
    assert "playwright.performance.config.ts" in run
    assert "performance-topbar-responsive.spec.ts" in run
    condition = step.get("if", "")
    assert TIER_CONDITION in condition
    assert "!cancelled()" in condition
    assert condition.startswith("${{ ") and condition.endswith(" }}")
    lock = LOCK_NAME_RE.search(run)
    assert lock is not None and lock.group(1) == LOCK_NAME
    reap = REAP_PORTS_RE.search(run)
    assert reap is not None, "topbar gate must reap its fixed ports under the host lock"
    assert frozenset(reap.group(1).split()) == PORTS
    suite = SUITE_RE.search(run)
    assert lock is not None and reap is not None and suite is not None
    order = (lock.start(), reap.start(), suite.start())
    assert order == tuple(sorted(order)), "locked step order must be lock, reap, suite"


@pytest.mark.requirement("PERF-UI-06")
def test_extended_yml_no_longer_runs_topbar_responsive() -> None:
    """[if] nightly extended still owns the spec [then] regressions skip the gate, [else stop]."""
    doc = yaml.safe_load(E2E.read_text(encoding="utf-8"))
    extended_runs = [step.get("run", "") for step in doc["jobs"]["extended"]["steps"]]
    assert not any(TOPBAR_SPEC_BASENAME in run for run in extended_runs)
