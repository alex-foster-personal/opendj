"""Pure, read-only comparison of selected test files with main-red evidence.

Selections are canonical repository-relative module paths supplied by the caller.
Unread inputs or any unsupported red identity take precedence over overlap.
Known empty collections are valid evidence and compare as disjoint. This module
does no I/O and makes no admission-policy or baseline-freshness decision.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ScopedRed:
    verdict: Literal["overlap", "disjoint", "unknown"]
    overlapping_identities: tuple[str, ...]


def _test_file(identity: str) -> str | None:
    """Extract a canonical pytest module without altering the original evidence."""
    for prefix in ("FAILED ", "ERROR "):
        if identity.startswith(prefix):
            identity = identity.removeprefix(prefix)
            break
    test_file, separator, node = identity.partition("::")
    if not separator or not node.strip():
        return None
    if not test_file.startswith("tests/") or not test_file.endswith(".py"):
        return None
    if "\\" in test_file or any(part in ("", ".", "..") for part in test_file.split("/")):
        return None
    return test_file


def classify(
    selected_test_files: Iterable[str] | None,
    red_identities: frozenset[str] | None,
) -> ScopedRed:
    """Match whole module paths, retaining sorted overlapping identities verbatim.

    ``None`` means unread, unlike a known empty selection or red set. Any red
    entry outside the supported pytest identity format makes the entire result
    unknown, even if another entry overlaps or the selection is empty.
    """
    if selected_test_files is None or red_identities is None:
        return ScopedRed("unknown", ())

    selected = frozenset(selected_test_files)
    overlapping = []
    for identity in red_identities:
        test_file = _test_file(identity)
        if test_file is None:
            return ScopedRed("unknown", ())
        if test_file in selected:
            overlapping.append(identity)

    identities = tuple(sorted(overlapping))
    return ScopedRed("overlap" if identities else "disjoint", identities)
