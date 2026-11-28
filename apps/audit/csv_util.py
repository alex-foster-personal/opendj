"""Shared CSV I/O helpers for audit CLIs."""

from __future__ import annotations

from pathlib import Path

SYNC_CSV_ENCODING = "utf-8"


def ensure_parent_dir(path: Path) -> None:
    """Create parent directories for a CSV output path when missing."""
    path.parent.mkdir(parents=True, exist_ok=True)


__all__ = ["SYNC_CSV_ENCODING", "ensure_parent_dir"]
