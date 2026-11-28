"""Small argparse value parsers shared by reconcile CLIs."""

from __future__ import annotations


def parse_comma_ids(raw: str | None) -> list[str] | None:
    """Split a comma-separated ``--tracks`` value into stripped IDs."""
    if not raw:
        return None
    return [s.strip() for s in raw.split(",") if s.strip()]
