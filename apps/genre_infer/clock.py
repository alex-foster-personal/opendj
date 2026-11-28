"""UTC timestamps shared across genre-infer persistence and CLI artifacts."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now_iso_seconds() -> str:
    """The current instant as an ISO-8601 UTC string with second resolution."""
    return datetime.now(UTC).isoformat(timespec="seconds")


__all__ = ["utc_now_iso_seconds"]
