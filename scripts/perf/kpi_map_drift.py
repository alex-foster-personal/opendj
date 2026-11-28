"""Detect drift between the KPI map and the spec/thresholds it claims to track.

Split out of kpi_scorecard.py (Thu 10 Sep 2026) to keep that module under the
600-line file-size ratchet; these functions are a cohesive concern of their
own - "does the map still agree with the spec it was built from" - separate
from scoring a reading against a threshold.

Two drift shapes, deliberately different in how strict they are:

- `drift`/`budget_drift` compare id sets and cell TEXT verbatim. A spec
  changing prose without renaming a scenario is exactly the case id drift
  would miss, so budget_drift catches it without parsing meaning out of the
  prose - it forces a human to re-derive any number deliberately.
- `threshold_drift` closes the gap budget_drift cannot: a numeric
  budget/acceptable/breaking edited while the cell text it was derived from
  stays untouched leaves no textual signal at all, and would otherwise still
  ship a verdict against a threshold the spec no longer states.
"""

from __future__ import annotations

from scripts.perf.kpi_map_drift_cells import _direction_matches, _threshold_matches_cell, resolve_required
from scripts.perf.kpi_map_drift_per_kpi import _per_kpi_drift
from scripts.perf.kpi_map_drift_spec import budget_drift, class_drift, drift, spec_budget_cells, spec_scenario_ids

__all__ = [
    "budget_drift",
    "class_drift",
    "drift",
    "resolve_required",
    "spec_budget_cells",
    "spec_scenario_ids",
    "threshold_drift",
]


def threshold_drift(kpi_map: dict) -> list[str]:
    """The map's own scoring thresholds must match the spec cell they claim to
    score against, not just its prose (budget_drift's job above).

    budget_drift catches the spec's cell TEXT changing under the map. It
    cannot catch the reverse: a numeric threshold edited (typo, stale copy)
    while the cell text it was derived from stays untouched, which leaves no
    textual signal for budget_drift to see and still ships a verdict against
    a threshold the owning spec no longer states.

    A column whose cell asserts nothing this map's unit can compare against
    is silently left unchecked, not flagged - S4's own target cell ("p95
    frame delta <= display refresh interval") names no number by design, per
    its `missing_kpi` note: the 16.7/33.3ms bands are provisional stand-ins
    for a refresh-relative bound that has no fixed figure to check against
    yet. There is deliberately no separate "acceptable/breaking equal to
    budget" shorthand: that equality is itself no longer trusted as a signal
    that the column has nothing to check, since an accidental edit can
    produce the same equality by coincidence and must still be checked
    against the cell like any other value - "no comparable number in the
    cell" is the only condition that skips a column.

    A scenario's numeric bands mean nothing without knowing which side is
    good: `lower_is_better` flipped with the numbers left untouched passes
    every check above (a "PASS" reading is still <= budget, whichever way
    round it is compared) while silently inverting the verdict. This is
    checked once per scenario against the target cell's own comparator - the
    cell most reliably stating one - rather than per required KPI, since
    direction is a scenario-level scoring choice, not a per-KPI one.

    A scenario-level column with no comparable number in its cell now FAILS
    CLOSED too, mirroring `_per_kpi_drift`'s own opt-out below: an uncheckable
    scalar threshold is a value nothing can catch drifting, exactly the same
    defect as an uncheckable per-KPI one. The scenario's own top-level
    `unverifiable_columns` list is the explicit, reviewed opt-out for a
    genuinely qualitative cell (S1's "any audible glitch during a set", S3's
    "wrong-phase start, or no armed feedback") - distinct from a per-KPI
    entry's own list, which opts out that entry's column, not the scenario's.
    """
    problems: list[str] = []
    for sid, cfg in kpi_map["scenarios"].items():
        cells = cfg.get("spec_cells")
        if not cells:
            continue
        unit = str(cfg.get("unit", ""))
        lower_is_better = bool(cfg.get("lower_is_better", True))
        target_cell = str(cells.get("target", ""))
        if _direction_matches(lower_is_better, "target", target_cell) is False:
            problems.append(
                f"{sid} lower_is_better: map records {lower_is_better!r}, which "
                f"disagrees with the comparator in spec cell {target_cell!r}"
            )
        unverifiable = set(cfg.get("unverifiable_columns", []))
        for column, value in (
            ("target", cfg.get("budget")),
            ("acceptable", cfg.get("acceptable")),
            ("breaking", cfg.get("breaking")),
        ):
            if value is None:
                continue
            cell = str(cells.get(column, ""))
            matches = _threshold_matches_cell(float(value), unit, cell)
            if matches is False:
                problems.append(f"{sid} {column}: map records {value!r}, not found in spec cell {cell!r}")
            elif matches is None and column not in unverifiable:
                problems.append(
                    f"{sid} {column}: map records {value!r}, but spec cell {cell!r} "
                    f"states no comparable number to check it against"
                )
        problems.extend(_per_kpi_drift(sid, cfg, cells))
    return problems
