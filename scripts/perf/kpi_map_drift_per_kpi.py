"""Per-required-KPI and cache-state band threshold drift."""

from __future__ import annotations

import math
import re

from scripts.perf.kpi_map_drift_cells import (
    _per_kpi_family,
    _strict_family_candidates,
    _strict_family_operators,
    _threshold_matches_cell,
    resolve_required,
)


def _per_kpi_drift(sid: str, cfg: dict, cells: dict[str, str]) -> list[str]:
    """Each required KPI's OWN resolved budget/acceptable/breaking - the
    numbers `_resolve_required` hands to `verdict_for` - must match the spec
    cell it is scored against, not just the scenario's headline field.

    A plain-string required entry's resolved values ARE the scenario's own
    headline fields (`_resolve_required` copies them verbatim), so checking
    it here would only re-run the scalar check above a second time - worse,
    without that check's ms<->s conversion, so a plain-string entry recorded
    in a different unit family than its cell (S5, S8) would falsely report
    uncheckable. Only DICT-shaped `required` entries carry their OWN numbers
    distinct from the scenario headline, so only those are checked here; the
    case this exists for is S2/S4/S7, each of which requires a SECOND KPI
    carrying its own numbers in the SAME shared cell text as the first, which
    nothing validated before. Numbers are matched by rank within same-family
    DICT entries, in `required` order: the Nth ms-typed dict entry is checked
    against the Nth ms-tagged number the cell states.

    A required threshold with no comparable candidate now FAILS CLOSED (is a
    finding), not silently skipped: an uncheckable value is a value nothing
    can catch drifting, which is worse than a wrong one that at least a human
    reviewing this finding will see. A prose-only cell that is genuinely,
    deliberately unverifiable (S4's provisional target, S7's dropped-keystroke
    thresholds, S2's visual acceptable band sharing the audible-only cell)
    must instead name itself in that entry's `unverifiable_columns` list - an
    explicit, reviewed opt-out beside the entry it applies to, rather than an
    absence of candidates the code cannot tell apart from a stale number
    nobody meant to leave unchecked.

    Nested `cache_state_bands` are validated by `_cache_state_band_drift`
    separately; the entry's outer `unverifiable_columns` does not opt them out.

    A DICT entry also carries its OWN `lower_is_better` and `acceptable_strict`,
    each of which can diverge from the scenario headline `threshold_drift`
    already checks once, scenario-wide, against the target cell. Once a
    column's number is confirmed present at the right rank, this also checks
    that number's own leading comparator: for `target`, does it agree with
    this entry's `lower_is_better` (mirroring the scenario-level check, but
    keyed to the entry's own value and its own number's comparator rather
    than the cell's first one); for `acceptable`, does its comparator's
    strictness (no `=` means exclusive) agree with this entry's
    `acceptable_strict`. Both are skipped, like the numeric check above, when
    the column opted out via `unverifiable_columns` or has no comparable
    number at its rank - a column already flagged uncheckable gains nothing
    from a second, redundant finding about its direction.
    """
    problems: list[str] = []
    family_rank: dict[str, int] = {}
    raw_entries = cfg.get("required", [])
    for raw, req in zip(raw_entries, resolve_required(cfg), strict=False):
        if isinstance(raw, str):
            continue
        family = _per_kpi_family(str(req.get("unit", "")))
        rank = family_rank.get(family, 0) + 1
        family_rank[family] = rank
        unverifiable = set(req.get("unverifiable_columns", []))
        problems.extend(_cache_state_band_drift(sid, req, cells))
        for column, value in (
            ("target", req.get("budget")),
            ("acceptable", req.get("acceptable")),
            ("breaking", req.get("breaking")),
        ):
            if value is None:
                continue
            cell = str(cells.get(column, ""))
            candidates = _strict_family_candidates(cell, family)
            if rank > len(candidates):
                if column in unverifiable:
                    continue
                problems.append(
                    f"{sid} {req['kpi']} {column}: map records {value!r}, but spec cell "
                    f"{cell!r} states no comparable number to check it against"
                )
                continue
            if not math.isclose(candidates[rank - 1], float(value), rel_tol=1e-9, abs_tol=1e-9):
                problems.append(f"{sid} {req['kpi']} {column}: map records {value!r}, not found in spec cell {cell!r}")
                continue
            operator = _strict_family_operators(cell, family)[rank - 1]
            problem = _per_kpi_operator_problem(sid, cfg, req, column, operator, cell)
            if problem is not None:
                problems.append(problem)
    return problems


def _per_kpi_operator_problem(
    sid: str, cfg: dict, req: dict, column: str, operator: str | None, cell: str
) -> str | None:
    """One required entry's own direction (`target`) or strictness
    (`acceptable`) against the comparator beside its own confirmed number.

    Split out of `_per_kpi_drift`'s loop to keep that function's own branch
    count under the file's complexity ceiling; the two checks share nothing
    but the "no comparator, nothing to compare" early-out.
    """
    if operator is None:
        return None
    if column == "target":
        lower_is_better = bool(req.get("lower_is_better", cfg.get("lower_is_better", True)))
        cell_is_upper_bound = operator.startswith("<")
        if cell_is_upper_bound != lower_is_better:
            return (
                f"{sid} {req['kpi']} lower_is_better: map records "
                f"{lower_is_better!r}, which disagrees with the comparator "
                f"beside its own number in spec cell {cell!r}"
            )
        return None
    if column == "acceptable":
        acceptable_strict = bool(req.get("acceptable_strict", False))
        cell_is_strict = operator in ("<", ">")
        if cell_is_strict != acceptable_strict:
            return (
                f"{sid} {req['kpi']} acceptable_strict: map records "
                f"{acceptable_strict!r}, which disagrees with the comparator "
                f"beside its own number in spec cell {cell!r}"
            )
    return None


def _cache_state_numeric_pair(band: object) -> tuple[float, float] | None:
    """Budget and acceptable floats when the nested band is well-formed."""
    if not isinstance(band, dict):
        return None
    budget = band.get("budget")
    acceptable = band.get("acceptable")
    bad = (
        isinstance(budget, bool)
        or not isinstance(budget, (int, float))
        or isinstance(acceptable, bool)
        or not isinstance(acceptable, (int, float))
    )
    if bad:
        return None
    return float(budget), float(acceptable)


def _cache_state_naming_columns(state: object, cells: dict[str, str]) -> list[str]:
    needle = str(state).lower()
    return [
        col
        for col in ("target", "acceptable")
        if re.search(rf"\b{re.escape(needle)}\b", str(cells.get(col, "")).lower())
    ]


def _cache_state_threshold_problems(
    sid: str,
    kpi: str,
    state: object,
    band: dict,
    unit: str,
    cells: dict[str, str],
    naming: list[str],
) -> list[str]:
    if len(naming) == 2:
        field_checks = (
            ("budget", "target", float(band["budget"])),
            ("acceptable", "acceptable", float(band["acceptable"])),
        )
    else:
        col = naming[0]
        field_checks = (
            ("budget", col, float(band["budget"])),
            ("acceptable", col, float(band["acceptable"])),
        )
    problems: list[str] = []
    for field, col, value in field_checks:
        cell = str(cells.get(col, ""))
        matches = _threshold_matches_cell(value, unit, cell)
        if matches is False:
            problems.append(
                f"{sid} {kpi} cache_state_bands.{state}.{field}: map records "
                f"{band[field]!r}, not found in spec cell {cell!r}"
            )
        elif matches is None:
            problems.append(
                f"{sid} {kpi} cache_state_bands.{state}.{field}: map records "
                f"{band[field]!r}, but spec cell {cell!r} states no comparable number "
                "to check it against"
            )
    return problems


def _cache_state_order_problem(
    sid: str,
    kpi: str,
    state: object,
    budget: float,
    acceptable: float,
    breaking: object,
    lower: bool,
) -> str | None:
    if breaking is None:
        return None
    br = float(breaking)
    out_of_order = (budget > acceptable or acceptable > br) if lower else (budget < acceptable or acceptable < br)
    if not out_of_order:
        return None
    return (
        f"{sid} {kpi} cache_state_bands.{state}: band budget={budget!r}/"
        f"acceptable={acceptable!r} against breaking={breaking!r} is out of "
        "order, so verdict_for can never reach BREAKING"
    )


def _cache_state_one_band_drift(
    sid: str,
    kpi: str,
    unit: str,
    state: object,
    band: object,
    cells: dict[str, str],
    breaking: object,
    lower: bool,
) -> list[str]:
    """Drift findings for one nested cache_state band entry."""
    problems: list[str] = []
    pair = _cache_state_numeric_pair(band)
    if pair is None:
        problems.append(
            f"{sid} {kpi} cache_state_bands.{state}: band must carry numeric budget and acceptable, got {band!r}"
        )
        return problems
    budget_f, acceptable_f = pair
    naming = _cache_state_naming_columns(state, cells)
    if not naming:
        problems.append(
            f"{sid} {kpi} cache_state_bands.{state}: no spec target/acceptable cell names "
            f"{state!r}, so its band cannot be checked against the spec"
        )
    else:
        assert isinstance(band, dict)
        problems.extend(_cache_state_threshold_problems(sid, kpi, state, band, unit, cells, naming))
    order = _cache_state_order_problem(sid, kpi, state, budget_f, acceptable_f, breaking, lower)
    if order is not None:
        problems.append(order)
    return problems


def _cache_state_band_drift(sid: str, req: dict, cells: dict[str, str]) -> list[str]:
    """Each nested cache_state band against the spec cell that names its state.

    PR #1632 thread r3979674318: `_resolve_cache_state_band` feeds these numbers
    into `verdict_for`, so they are scoring thresholds like budget/acceptable.
    The required entry's outer `unverifiable_columns` does NOT apply here.
    """
    bands = req.get("cache_state_bands")
    if not bands:
        return []
    kpi = str(req.get("kpi", "?"))
    unit = str(req.get("unit", ""))
    lower = bool(req.get("lower_is_better", True))
    breaking = req.get("breaking")
    if not isinstance(bands, dict) or not bands:
        return [f"{sid} {kpi} cache_state_bands: must be a non-empty dict, got {bands!r}"]
    problems: list[str] = []
    for state, band in bands.items():
        problems.extend(_cache_state_one_band_drift(sid, kpi, unit, state, band, cells, breaking, lower))
    return problems
