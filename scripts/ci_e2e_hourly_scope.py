"""Whether e2e.yml's hourly run on main has anything to test (issue #17178).

The hourly tests what changed since the last commit a scheduled gate finished on
(ADR-NEW-e2e-hourly-tests-the-diff). `scripts.ci_e2e_admission` finds that commit,
`scripts.ci_required_gate scope` calls this with the files changed since it, and
`scripts.ci_e2e_selection select --base` then picks the specs and gates.

A pull request's path rules decide first. Its smoke tier (`E2E_SMOKE_TIER_PATHS`) is not enough
to skip on: `apps/*.py` there matches Python the engine imports, and `tests/` files in scope are
the ones Playwright reads. So a smoke-tier change set is skipped only when the selector's own
import graph says the engine reaches none of it.

  - [if] a changed module the engine imports is skipped [then] an engine fault waits for the nightly, [else stop].
  - [if] CI scripts or tests alone run the gate [then] seats burn on a diff that cannot change the UI, [else stop].
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from pathlib import Path

from scripts.ci_e2e_selection_constants import FullSuite
from scripts.ci_e2e_selection_select import engine_reason
from scripts.ci_pr_scope import E2E_PATHS_IGNORE
from scripts.ci_required_gate import SHORT_SHA, ScopeDecision, decide_scope

#: The `tests/` trees `E2E_PATHS_IGNORE` re-includes, because Playwright consumes them.
PLAYWRIGHT_TEST_INPUTS = tuple(
    pattern[1:].removesuffix("**") for pattern in E2E_PATHS_IGNORE if pattern.startswith("!tests/")
)


def decide_hourly_scope(
    changed_files: Sequence[str], base: str, gate_scripts: Collection[str], root: Path
) -> ScopeDecision:
    """In scope at the full tier, or out of scope: the hourly has no smoke run of its own.

    An empty diff is out of scope: `base` was tested and its tree is this one, for example
    after a change and its revert.
    """
    since = f"since {base[:SHORT_SHA]}, the last commit a scheduled gate finished on"
    if not changed_files:
        return ScopeDecision(False, f"no file differs {since}")
    decision = decide_scope("e2e.yml", "pull_request", changed_files, gate_scripts)
    if not decision.in_scope:
        return ScopeDecision(False, f"{decision.reason}, {since}")
    reason = decision.reason if decision.e2e_tier == "full" else _smoke_tier_reach(changed_files, root)
    if reason is None:
        return ScopeDecision(False, f"nothing the UI is built, served or tested from changed {since}")
    return ScopeDecision(True, f"{reason}, {since}", "full")


def _smoke_tier_reach(changed_files: Sequence[str], root: Path) -> str | None:
    """What in a smoke-tier change set can still change the UI under test, or None."""
    read = [path for path in changed_files if path.startswith(PLAYWRIGHT_TEST_INPUTS)]
    if read:
        return f"Playwright reads {read[0]}"
    try:
        return engine_reason(changed_files, root)
    except FullSuite as unmeasured:
        return str(unmeasured)
