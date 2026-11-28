"""``opendj perf-card``: the top-bar performance card rows (PLATFORM-14669, issue #12354).

    opendj [--json] perf-card

Reads ``GET /api/v1/performance/telemetry/card``. ``--json`` prints the route's
answer unchanged; text mode prints one ``name: value`` line per row, then its
explainer and detail, so an agent sees what the top bar's hover card shows.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from apps.opendj_cli import api_cli

ROUTE = "/api/v1/performance/telemetry/card"
USAGE = "usage: opendj [--json] perf-card"


def format_rows(body: Mapping[str, object]) -> str:
    """Plain text for the card body: one block per row, headed by name and value."""
    rows = body.get("rows")
    lines: list[str] = []
    if not body.get("available"):
        lines.append("no client performance sample yet (open the performance page)")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        lines.append(f"{row.get('name')}: {row.get('value')}")
        lines.append(f"  {row.get('explainer')}")
        lines.append(f"  {row.get('detail')}")
    return "\n".join(lines)


def run(rest: Sequence[str], *, as_json: bool = False, lock: Path | None = None) -> int:
    """Fetch the card rows; JSON passes the route's body through, text formats it."""
    if rest:
        print(USAGE, file=sys.stderr)
        return 1
    if as_json:
        return api_cli.run(["GET", ROUTE], as_json=True, lock=lock)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = api_cli.run(["GET", ROUTE], as_json=True, lock=lock)
    if code != api_cli.EXIT_OK:
        sys.stdout.write(buffer.getvalue())
        return code
    print(format_rows(json.loads(buffer.getvalue())))
    return code
