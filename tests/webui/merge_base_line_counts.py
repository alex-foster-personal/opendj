"""Read requested paths' line counts at a revision with one Git subprocess."""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from subprocess import CalledProcessError, run


def line_counts_at(ref: str, rels: Iterable[str], cwd: Path) -> dict[str, int]:
    """Return zero for empty or absent paths; propagate Git and framing failures."""
    counts = dict.fromkeys(rels, 0)
    if not counts:
        return counts
    result = run(
        ["git", "--literal-pathspecs", "grep", "-z", "-c", "-e", "", ref, "--", *counts],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)

    remaining = result.stdout
    prefix = os.fsencode(ref + ":")
    while remaining:
        field, nul, tail = remaining.partition(b"\0")
        raw_count, newline, remaining = tail.partition(b"\n")
        if not nul or not newline or not field.startswith(prefix) or not raw_count.isdigit():
            raise ValueError("Malformed git grep line-count record")
        rel = os.fsdecode(field[len(prefix) :])
        if rel not in counts:
            raise ValueError(f"Unexpected git grep path: {rel!r}")
        counts[rel] = int(raw_count)
    return counts
