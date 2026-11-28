"""Parse spec cell numbers and comparators for threshold drift checks."""

from __future__ import annotations

import math
import re

_PERCENTILE_LABEL = re.compile(r"p\d{2,3}")
_CELL_NUMBER = re.compile(r"(-?\d+(?:\.\d+)?)\s*(ms|s|%)?")
_DIRECTION = re.compile(r"(<=|>=|<|>)\s*-?\d")
_FAMILY_TAG = {"ms": "ms", "s": "s", "pct": "%", "ratio": "%", "bare": None}
_FAMILY_SCALE = {"ratio": 0.01}
_CELL_NUMBER_OP = re.compile(r"(<=|>=|<|>)?\s*(-?\d+(?:\.\d+)?)\s*(ms|s|%)?")


def resolve_required(cfg: dict) -> list[dict]:
    """Normalize each required KPI into its own name/unit/threshold set.

    A plain KPI name (the common shape: one required KPI) inherits the
    scenario's single budget/acceptable/breaking/unit. A dict entry carries
    its own, for a scenario whose required KPIs do not share one threshold -
    S2's visual-feedback KPI budgets at 16ms while its audible KPI budgets at
    30ms, and scoring the visual reading against the audible band is the same
    invented-threshold defect as picking a threshold out of thin air.
    """
    resolved = []
    for entry in cfg.get("required", []):
        if isinstance(entry, str):
            resolved.append(
                {
                    "kpi": entry,
                    "unit": cfg.get("unit", ""),
                    "budget": cfg.get("budget"),
                    "acceptable": cfg.get("acceptable"),
                    "breaking": cfg.get("breaking"),
                    "lower_is_better": cfg.get("lower_is_better", True),
                }
            )
        else:
            resolved.append(entry)
    return resolved


def _unit_wants(unit: str) -> tuple[bool, bool]:
    """(wants_ms, wants_pct) parsed from a KPI's declared unit string."""
    lowered = unit.lower()
    return "ms" in lowered, ("%" in unit or "pct" in lowered)


def _is_ratio(unit: str) -> bool:
    """A `ratio` KPI is a fraction (0.6) that its spec cell states as a
    percentage ("<=60%"), so the two compare after dividing the cell by 100."""
    return unit.strip().lower() == "ratio"


def _threshold_matches_cell(threshold: float, unit: str, cell: str) -> bool | None:
    """Does the FIRST number in `cell` assert `threshold` (recorded in `unit`)?

    Returns None when the column asserts nothing checkable: no number is
    present, or the first number's unit does not convert to `unit`'s family.
    Only the first number is read, never a later one in the same cell - spec
    prose routinely names a second, unrelated number afterward (a sampling
    window, a denominator, e.g. S4's "<5% dropped frames per 10s window"),
    and matching against whichever number happens to convert would let that
    window size stand in for a threshold it was never meant to describe.

    ms and plain seconds convert into each other in both directions (a
    seconds-based scenario scored against a spec cell stated in milliseconds
    must still be checked, not silently skipped for the unit not matching
    literally). A leading percentile label (p95, p50, ...) is stripped first
    so a KPI's own percentile marker is never read as its threshold value.
    """
    wants_ms, wants_pct = _unit_wants(unit)
    stripped = _PERCENTILE_LABEL.sub("", cell)
    match = _CELL_NUMBER.search(stripped)
    if match is None:
        return None
    value = float(match.group(1))
    cell_unit = match.group(2)
    if cell_unit == "ms":
        if wants_pct:
            return None
        if not wants_ms:
            value /= 1000
    elif cell_unit == "s":
        if wants_pct:
            return None
        if wants_ms:
            value *= 1000
    elif cell_unit == "%":
        if _is_ratio(unit):
            value /= 100
        elif not wants_pct:
            return None
    return math.isclose(value, threshold, rel_tol=1e-9, abs_tol=1e-9)


def _direction_matches(lower_is_better: bool, column: str, cell: str) -> bool | None:
    """Does `cell`'s comparator, immediately before its first number, agree
    with `lower_is_better`?

    Returns None when the cell states no comparator right before a number -
    a prose-only cell (S4's provisional target, S1's qualitative breaking)
    asserts no checkable direction, the same "nothing to compare against"
    case the numeric checks already skip rather than flag.

    `target`/`acceptable` read as an upper bound when lower_is_better (a
    smaller reading is the good one, so the cell says "<=" or "<"), and a
    lower bound otherwise (">=" or ">"). `breaking` is the opposite sense:
    it names the bound a reading must NOT cross, so a lower-is-better
    scenario's breaking cell reads ">" (exceeding an upper ceiling breaks
    it), while a higher-is-better scenario's breaking cell reads "<"
    (falling under a floor breaks it).
    """
    match = _DIRECTION.search(cell)
    if match is None:
        return None
    cell_is_upper_bound = match.group(1).startswith("<")
    if column == "breaking":
        cell_is_upper_bound = not cell_is_upper_bound
    return cell_is_upper_bound == lower_is_better


def _per_kpi_family(unit: str) -> str:
    wants_ms, wants_pct = _unit_wants(unit)
    if _is_ratio(unit):
        return "ratio"
    if wants_pct:
        return "pct"
    if wants_ms:
        return "ms"
    if unit.strip().lower() == "s":
        return "s"
    return "bare"


def _strict_family_candidates(cell: str, family: str) -> list[float]:
    """Numbers in `cell` whose OWN unit tag literally matches `family`, with
    no cross-unit conversion - "ms" only for a `ms`-tagged number, "pct" only
    for `%`, "bare" only for an untagged number, and so on.

    Conversion is deliberately excluded here, unlike `_threshold_matches_cell`
    above: two required KPIs often share one cell, and the OTHER one's number
    routinely carries a convertible unit that has nothing to do with this KPI
    (S4's acceptable cell states a dropped-frame percentage AND a "10s window"
    duration; converting that window into milliseconds would make it collide
    with the frame-delta KPI's own ms-typed threshold and validate against a
    sample window instead). Restricting a family to its own literal tag keeps
    every match referring to a number that could plausibly BE that KPI's own
    threshold, at the cost of leaving a real edit undetected when the cell
    states its bound in prose with no attached digit at all (S7's
    dropped-keystroke breaking is exactly this: "or dropped keystrokes"
    asserts a zero threshold with no literal 0 in the text - the same class
    of gap as a target cell with no number in it at all).
    """
    stripped = _PERCENTILE_LABEL.sub("", cell)
    wants_tag = _FAMILY_TAG[family]
    scale = _FAMILY_SCALE.get(family, 1.0)
    return [float(raw) * scale for raw, cell_unit in _CELL_NUMBER.findall(stripped) if (cell_unit or None) == wants_tag]


def _strict_family_operators(cell: str, family: str) -> list[str | None]:
    """The same rank-by-family walk as `_strict_family_candidates`, returning
    each matched number's OWN leading comparator (or None when it has none)
    instead of its value.

    The comparator immediately in front of a candidate is that candidate's
    own direction, not the cell's first comparator overall - S2's target cell
    states "<=30ms audible, <=16ms visual", and the second KPI's comparator
    must come from beside ITS OWN number, not be borrowed from the first.
    """
    stripped = _PERCENTILE_LABEL.sub("", cell)
    wants_tag = _FAMILY_TAG[family]
    return [
        (op or None) for op, raw, cell_unit in _CELL_NUMBER_OP.findall(stripped) if (cell_unit or None) == wants_tag
    ]
