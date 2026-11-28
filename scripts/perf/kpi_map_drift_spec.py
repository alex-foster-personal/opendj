"""Spec table parsing and verbatim text drift for the KPI map."""

from __future__ import annotations

import re

_SCENARIO_ROW = re.compile(r"^\|\s*(S\d+|[A-Z]+(?:-[A-Z]+)+)\s*\|", re.MULTILINE)


def spec_scenario_ids(spec_text: str) -> list[str]:
    """Scenario ids as the spec itself declares them, in table order.

    Only the id column is parsed. Parsing the whole table would couple this
    tool to the spec's prose formatting, which changes often; the id column is
    the one part that cannot change without the scenario set changing.

    An id is either the numbered `S\\d+` shape (S1..S13) or a hyphenated
    all-caps name (BOOT-LIB), which needs at least one hyphen precisely so it
    is not confused with the `T1`/`T2`/`B1`..`B4` ids used by this same
    document's unrelated Findings and Bet tables further down - those are a
    single letter plus digits, no hyphen, and must stay invisible here.
    """
    seen: list[str] = []
    for match in _SCENARIO_ROW.finditer(spec_text):
        sid = match.group(1)
        if sid not in seen:
            seen.append(sid)
    return seen


def drift(kpi_map: dict, spec_ids: list[str]) -> tuple[list[str], list[str]]:
    """Scenarios the spec has and the map lacks, and the reverse."""
    mapped = list(kpi_map["scenarios"].keys())
    return ([s for s in spec_ids if s not in mapped], [s for s in mapped if s not in spec_ids])


def spec_budget_cells(spec_text: str) -> dict[str, dict[str, str]]:
    """The Class, Target, Acceptable and Breaking cells of each scenario row, verbatim.

    Splitting a markdown row on the pipe is robust enough while the table keeps
    its shape, and a row whose shape changed is skipped rather than guessed at,
    which surfaces as a drift finding because its cells will not match. The
    table's own header is "# | Scenario | Class | Target | Acceptable |
    Breaking | Instrumented today?", so `parts[2]` is Class.
    """
    cells: dict[str, dict[str, str]] = {}
    for line in spec_text.splitlines():
        if not _SCENARIO_ROW.match(line):
            continue
        parts = [c.strip() for c in line.split("|")[1:-1]]
        if len(parts) < 6:
            continue
        cells.setdefault(
            parts[0],
            {
                "class": parts[2],
                "target": parts[3],
                "acceptable": parts[4],
                "breaking": parts[5],
            },
        )
    return cells


def class_drift(kpi_map: dict, spec_text: str) -> list[str]:
    """A scenario's Class column reclassified in the spec without its id
    changing, which nothing else here catches: budget_drift compares Target/
    Acceptable/Breaking prose only, and a class change alone can leave every
    one of those cells, and the scenario id, untouched - the stable id is
    exactly what let a P0 reclassified to P2 keep scoring against its old,
    now-wrong severity with no other signal that anything moved.
    """
    found = spec_budget_cells(spec_text)
    problems: list[str] = []
    for sid, cfg in kpi_map["scenarios"].items():
        current = found.get(sid)
        if current is None:
            continue
        recorded = str(cfg.get("class", ""))
        if recorded != current["class"]:
            problems.append(f"{sid} class: spec now reads {current['class']!r}, the map records {recorded!r}")
    return problems


def budget_drift(kpi_map: dict, spec_text: str) -> list[str]:
    """Budget text in the map that no longer matches the spec it was copied from.

    The map duplicates every threshold as a machine-readable number, so the
    spec can change a Target without renaming anything and the tool would go on
    scoring against the stale copy. Comparing the spec's cell TEXT verbatim
    catches any such edit without parsing prose into numbers, and forces a
    human to re-derive the numbers deliberately.
    """
    found = spec_budget_cells(spec_text)
    problems: list[str] = []
    for sid, cfg in kpi_map["scenarios"].items():
        recorded = cfg.get("spec_cells")
        if not recorded:
            problems.append(f"{sid}: the map records no spec_cells, so budget drift cannot be detected for it")
            continue
        current = found.get(sid)
        if current is None:
            problems.append(f"{sid}: no parseable budget row found in the spec")
            continue
        problems.extend(
            f"{sid} {column}: spec now reads {current[column]!r}, the map was built against {recorded.get(column)!r}"
            for column in ("target", "acceptable", "breaking")
            if str(recorded.get(column, "")) != current[column]
        )
    return problems
