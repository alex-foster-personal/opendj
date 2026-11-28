"""Did a review finding's line change since the reviewed head? (critical-path report, recommendation 2)

A new P1 on a line unchanged since the last reviewed head can become a follow-up rather than a
blocking thread. This module only answers the question, from a plain unified diff between the
reviewed head and the current head; it makes no git or network call and changes no blocking or
merge rule.

Requirements (mini-PRD):
  / changed_new_lines maps each `+++ b/<path>` to the new-side line numbers its hunks add.
    [if] a hunk `@@ -40,2 +40,3 @@` adding line 42 does not list 42 for that path [then] broken
  / finding_verdict is `changed` only for an added line, `unchanged` for any other line or file.
    [if] a line outside every hunk's added lines reads `changed` [then] broken
  / With no reviewed head or no readable diff there is no baseline.
    [if] reviewed_head None or changed None reads `unchanged` [then] broken
"""

from __future__ import annotations

import re
from typing import Literal

Verdict = Literal["changed", "unchanged", "no-baseline"]

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def changed_new_lines(unified_diff: str) -> dict[str, set[int]]:
    """New-side line numbers each file's hunks add, keyed by the `+++ b/` path."""
    changed: dict[str, set[int]] = {}
    path: str | None = None
    line: int | None = None
    for raw in unified_diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:].split("\t", 1)[0]
            path = target[2:] if target.startswith("b/") else None
            line = None
            continue
        if raw.startswith("--- "):
            continue
        hunk = _HUNK.match(raw)
        if hunk is not None:
            line = int(hunk.group(1))
            continue
        if path is None or line is None:
            continue
        if raw.startswith("+"):
            changed.setdefault(path, set()).add(line)
            line += 1
        elif raw.startswith(" ") or raw == "":
            # A context line; some tools strip the lone space from an empty one.
            line += 1
        elif raw.startswith("\\"):
            continue
        elif raw.startswith("-"):
            continue
        else:
            line = None
    return changed


def finding_verdict(
    path: str,
    line: int,
    reviewed_head: str | None,
    changed: dict[str, set[int]] | None,
) -> Verdict:
    """`changed` when the diff since `reviewed_head` adds `path:line`; `no-baseline` without one."""
    if reviewed_head is None or changed is None:
        return "no-baseline"
    return "changed" if line in changed.get(path, set()) else "unchanged"
