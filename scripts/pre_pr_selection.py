"""The pre-PR gate's pytest selection: CI's own change-scoped set, as JSON (issue #16876, OPS-44).

`scripts/pre_pr_gate.py test` used to run every module the static import graph reached from
the change (348 modules on issue #9970's lane, killed at 960 s with no failing test). CI runs a
smaller set for the same diff: `scripts/ci_test_selection_rules.py` `select_tests`, fitted to
the hard runner-minute cap in `ci/test-budget.yml`. This asks CI's selector the same question
for the working tree, so a lane builder never debugs a test CI would not pick for the change.

Run inside the pytest environment CI builds (it needs PyYAML):

    .venv/bin/python -m scripts.pre_pr_selection --base <merge base>   # change paths on stdin, JSON

The lane spends the same cap (`pr_head`) on the modules nearest the change, so sets CI may run
at the head are left to CI. Each is named in the result, never hidden:
    guards_left_to_ci  whole-tree guards of `ci/pr-always-run.txt` with no strong link to the change.
                       They run on every head whatever it changed, and since they alone overflow the
                       cap, fitting them first would push out the tests that import the change.
    weak_left_to_ci    modules only a name, a tree or test data links to the change.
    dropped_by_cap     modules past the cap, farthest from the change first.
One set is added: a changed test module the shard lane ignores (tests/analysis and its
siblings run in their own CI lanes), because it is the builder's own test.

Exit codes: 0 with a JSON `LaneSelection` as the last stdout line; 2 with the reason on stderr
when the selection cannot be computed. A failure is never an empty selection, and an empty
selection says why in `empty_reason`.

Requirements:
  - done+ran+tests: the selection is CI's selector's, less the named sets above.
      [if] the lane selects a module CI's selector does not [then] fail [then ⛔️]
      [if] a module CI's selector chose is neither selected nor named as left to CI [then] fail [then ⛔️]
      [if] a changed test module is not selected [then] fail [then ⛔️]
  - done+ran+tests: a selection that cannot be computed exits 2.
      [if] the budget config is missing [then] exit 2, no JSON [then ⛔️]
      [if] the durations ledger is missing [then] exit 2, no JSON [then ⛔️]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from scripts.affected_tests import REPO
from scripts.ci_derived_inputs import pinned_derived_guards
from scripts.ci_local_affected import WORKFLOW, Unmeasured, lane_ignores
from scripts.ci_test_budget import BudgetError, fit, load_config, unpriced_module_seconds
from scripts.ci_test_selection_rules import (
    CAPPED_REST_DISTANCE,
    DURATIONS_NAME,
    TREE_BOOKKEEPING_REASON,
    WEAK_RULES,
    FullSuite,
    Policy,
    always_run_modules,
    capped_full_selection,
    select_tests,
)
from scripts.ci_test_selection_shards import module_durations

BUDGET = "ci/test-budget.yml"
#: The reasons that mean "on every head, whatever it changed"; any other reason is change-scoped.
#: `select_tests` writes the first, `capped_full_selection` (a change CI cannot narrow) the second.
EVERY_HEAD_REASONS = (
    "always run (whole-tree guard)",
    "capped full suite: whole-tree guard",
    "capped full suite: rest of the lane",
    # Any Python change selects these three. One starts whole pytest runs: 78 s alone, and over
    # 180 s for a single test at 3 load per CPU (CI run 45581590042), past the lane's test timeout.
    TREE_BOOKKEEPING_REASON,
)
#: CI's own TEST-CUT item 2 (`CI_PR_DEMOTE_WEAK_LINKS=tests`): a module only a name or a coupling
#: links to the change is left to CI, so a docs or requirement line does not select 60 modules.
LANE_POLICY = Policy(demote_weak_under=("tests",))
EXIT_REFUSED = 2


@dataclass(frozen=True)
class LaneSelection:
    selected_modules: list[str]
    guards_left_to_ci: list[str]
    dropped_by_cap: list[str]
    #: Changed tests outside the shard lane, run here because they are the change's own.
    own_outside_lane: list[str]
    weak_left_to_ci: list[str]
    #: Why CI's selector could not narrow the change and ranked the whole lane instead, or None.
    not_narrowed: str | None
    #: `.test_durations` seconds, an unrecorded module at CI's price for one.
    planned_seconds: float
    unpriced: list[str]
    empty_reason: str | None


def is_test_module(path: str) -> bool:
    name = Path(path).name
    return path.startswith("tests/") and name.startswith("test_") and name.endswith(".py")


def _unconditional(reasons: list[str]) -> bool:
    """True when nothing but the every-head list, or a weak link, selected a guard."""
    return all(reason.startswith(EVERY_HEAD_REASONS + WEAK_RULES) for reason in reasons)


def select_for_lane(root: Path, changed: list[str], added: list[str], base: str) -> LaneSelection:
    """CI's fitted selection for this change set, split into what the lane runs and leaves to CI."""
    ignores = [line.removeprefix("--ignore=") for line in lane_ignores((root / WORKFLOW).read_text(encoding="utf-8"))]
    budget = load_config(root / BUDGET)
    pinned = tuple(pinned_derived_guards(root, changed, base))
    not_narrowed: str | None = None
    try:
        selection = select_tests(changed, ignores, root, LANE_POLICY, added=added, pinned=pinned)
    except FullSuite as unnarrowable:
        # The same answer CI's hard cap gives (ci_test_selection_decide `_select_or_cap`).
        if not budget.hard:
            raise
        not_narrowed = str(unnarrowable)
        selection = capped_full_selection(changed, ignores, root, added, pinned)
    always_run = set(always_run_modules(root))
    guards = sorted(m for m in selection.modules if m in always_run and _unconditional(selection.reasons[m]))
    rest: list[str] = []
    if not_narrowed is not None:  # the rest of the lane is not change-scoped, however cheap
        rest = [m for m in selection.modules if selection.distance[m] >= CAPPED_REST_DISTANCE]
    candidates = sorted(set(selection.modules) - set(guards) - set(rest))
    durations = module_durations(json.loads((root / DURATIONS_NAME).read_text(encoding="utf-8")))
    fitted = fit(
        candidates, selection.reasons, durations, budget.for_context(False), budget,
        selection.distance, tuple(guard for guard, _ in pinned),
    )  # fmt: skip
    own = {p for p in changed if is_test_module(p) and (root / p).is_file() and p not in selection.reasons}
    unpriced = unpriced_module_seconds(durations)
    kept = set(fitted.kept)
    modules = sorted(kept | own)
    empty_reason = None
    if not modules:
        empty_reason = (
            f"0 tests selected: CI's selector reaches no test module from the {len(changed)} changed path(s) "
            f"({len(guards)} whole-tree guard(s), {len(selection.demoted)} weakly linked and "
            f"{len(fitted.dropped) + len(rest)} module(s) over the cap, left to CI)"
        )
    return LaneSelection(
        selected_modules=modules,
        guards_left_to_ci=guards,
        dropped_by_cap=sorted([*fitted.dropped, *rest]),
        own_outside_lane=sorted(own),
        weak_left_to_ci=sorted(selection.demoted),
        not_narrowed=not_narrowed,
        planned_seconds=round(sum(durations.get(m, unpriced) for m in modules), 1),
        unpriced=[m for m in modules if m not in durations],
        empty_reason=empty_reason,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--base", required=True, help="the merge base the change is diffed against")
    arguments = parser.parse_args(argv)
    try:
        change = json.loads(sys.stdin.read())
        selected = select_for_lane(REPO, change["changed"], change["added"], arguments.base)
    except (FullSuite, Unmeasured, BudgetError, OSError, SyntaxError, ValueError, KeyError) as error:
        print(f"[ERROR] selection could not be computed: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_REFUSED
    print(json.dumps(asdict(selected)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
