"""Wire v13 agreement projection: a track's preferred path belongs to its machine.

Wire canonicalization still carries every column, including the path hint.
Only agreement comparisons erase that hint; all other columns remain visible.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def agreement_values(table: str, canonical: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a canonical row, neutralizing only ``tracks.file_path``."""
    values = dict(canonical)
    if table == "tracks" and "file_path" in values:
        values["file_path"] = None
    return values
