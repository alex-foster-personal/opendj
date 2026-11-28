"""``opendj variants report``: dwell accounting from the UI mirror (issue #15403)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_PAGE
from apps.opendj_cli.client import EngineClient, MalformedResult, NoPerformancePage
from apps.opendj_cli.origin import resolve_verified_origin
from apps.opendj_cli.refusal import fail as _fail

_USAGE = "usage: opendj variants report [--json]"


def _format_dwell(value: float) -> str:
    """Stringify a dwell second count without spurious rounding."""
    if value == int(value):
        return str(int(value))
    return json.dumps(value)


def dwell_report_rows(
    variants: Mapping[str, Mapping[str, Any]],
    export: Mapping[str, Any],
) -> list[tuple[str, str, str]]:
    """Rows for the dwell table: (id, value, dwell_s as text)."""
    picks = export.get("picks")
    if not isinstance(picks, list):
        raise MalformedResult("variant_picks_export has no picks array")

    if len(picks) == 0:
        rows: list[tuple[str, str, str]] = []
        for variant_id in sorted(variants):
            row = variants[variant_id]
            if not isinstance(row, Mapping):
                raise MalformedResult(f"variants.{variant_id} is not an object")
            default = row.get("default")
            if default is None:
                raise MalformedResult(f"variants.{variant_id} has no default")
            rows.append((variant_id, str(default), "0"))
        return rows

    dwell_s = export.get("dwell_s")
    if not isinstance(dwell_s, dict):
        raise MalformedResult("variant_picks_export has no dwell_s object")

    rows = []
    for variant_id in sorted(dwell_s):
        by_value = dwell_s[variant_id]
        if not isinstance(by_value, Mapping):
            raise MalformedResult(f"variant_picks_export.dwell_s.{variant_id} is not an object")
        for value in sorted(by_value):
            seconds = by_value[value]
            if not isinstance(seconds, (int, float)):
                raise MalformedResult(f"variant_picks_export.dwell_s.{variant_id}.{value} is not a number")
            rows.append((variant_id, str(value), _format_dwell(float(seconds))))
    return rows


def dwell_report_table(rows: Sequence[tuple[str, str, str]]) -> str:
    """Aligned text table for dwell rows."""
    if not rows:
        return "no variant dwell rows"
    header = ("id", "value", "dwell_s")
    table = [header, *rows]
    widths = [max(len(row[i]) for row in table) for i in range(3)]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in table)


def run(rest: Sequence[str], *, as_json: bool, lock: Path | None, timeout_s: float = 5.0) -> int:
    """Print dwell report from variant_picks_export on the UI mirror."""
    if rest:
        return _fail(as_json, "usage", _USAGE, EXIT_FAILED)
    client = EngineClient(origin=resolve_verified_origin(lock), timeout_s=timeout_s)
    try:
        mirror = client.mirror()
    except NoPerformancePage as error:
        return _fail(as_json, "no_page", str(error), EXIT_NO_PAGE)

    variants = mirror.get("variants")
    if not isinstance(variants, dict):
        raise MalformedResult("the UI mirror has no variants object; the page predates #10057")

    export = mirror.get("variant_picks_export")
    if not isinstance(export, dict):
        raise MalformedResult("the UI mirror has no variant_picks_export object; the page predates #15403 / #15402")

    if as_json:
        print(json.dumps(export, indent=2, sort_keys=True))
        return EXIT_CONFIRMED

    rows = dwell_report_rows(variants, export)
    print(dwell_report_table(rows))
    return EXIT_CONFIRMED
