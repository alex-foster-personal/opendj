"""``opendj variants``: the taste variants table, read from the UI mirror (issue #10057).

Every registered variant with its current value, default, options, and whether the engine that
plays it is the active one. ``opendj set_variant <id> <value>`` flips one through the bus.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, EXIT_NO_PAGE
from apps.opendj_cli.client import EngineClient, MalformedResult, NoPerformancePage
from apps.opendj_cli.origin import resolve_verified_origin
from apps.opendj_cli.refusal import fail as _fail

_USAGE = "usage: opendj variants [--json]"


def variants_table(variants: Mapping[str, Mapping[str, Any]]) -> str:
    """The mirror's ``variants`` as aligned text rows, one per variant, sorted by id."""
    if not variants:
        return "no taste variants are registered"
    rows = [("id", "value", "default", "options", "active")]
    for variant_id in sorted(variants):
        row = variants[variant_id]
        active = "yes" if row.get("active", True) else f"no ({row.get('engine', '?')})"
        rows.append(
            (variant_id, str(row["value"]), str(row["default"]), "|".join(str(o) for o in row["options"]), active)
        )
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows)


def run(rest: Sequence[str], *, as_json: bool, lock: Path | None, timeout_s: float = 5.0) -> int:
    """Print the variants table (or the raw ``variants`` object with --json)."""
    if rest:
        if rest[0] == "report":
            from apps.opendj_cli import variants_report

            return variants_report.run(rest[1:], as_json=as_json, lock=lock, timeout_s=timeout_s)
        return _fail(as_json, "usage", f"{_USAGE} or opendj variants report [--json]", EXIT_FAILED)
    client = EngineClient(origin=resolve_verified_origin(lock), timeout_s=timeout_s)
    try:
        mirror = client.mirror()
    except NoPerformancePage as error:
        return _fail(as_json, "no_page", str(error), EXIT_NO_PAGE)
    variants = mirror.get("variants")
    if not isinstance(variants, dict):
        raise MalformedResult("the UI mirror has no variants object; the page predates #10057")
    if as_json:
        print(json.dumps(variants, indent=2, sort_keys=True))
    else:
        print(variants_table(variants))
    return EXIT_CONFIRMED
