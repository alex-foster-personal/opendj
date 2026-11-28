"""Session id resolution for set recording."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from . import paths as sets_paths

# Poll cadence for deck-state sources (CONTEXT D2).
DEFAULT_POLL_INTERVAL_S = 0.5
# Heartbeat cadence (Plan 12-01 Step 5).
DEFAULT_HEARTBEAT_INTERVAL_S = 60.0

_SESSION_ID_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}(?:_\d+)?$")


# ---------------------------------------------------------------------------
# session id resolution
# ---------------------------------------------------------------------------


def _iso_session_id(now: datetime | None = None) -> str:
    dt = now or datetime.now(UTC)
    return dt.strftime("%Y-%m-%dT%H-%M-%S")


def resolve_session_id(
    requested: str | None = None,
    *,
    root: Path | None = None,
    now: datetime | None = None,
) -> str:
    """Return a collision-free session_id.

    If ``requested`` is given, validate + return as-is. Else build an
    ISO stamp and append ``_N`` if a dir already exists (CONTEXT open
    question on clock rollback).
    """
    base = sets_paths.resolve_sets_root(root)
    if requested is not None:
        if not _SESSION_ID_PATTERN.match(requested):
            raise ValueError(f"invalid session_id {requested!r}; expected YYYY-MM-DDTHH-MM-SS[_N]")
        return requested
    candidate = _iso_session_id(now)
    if not (base / candidate).exists():
        return candidate
    counter = 1
    while True:
        collide = f"{candidate}_{counter}"
        if not (base / collide).exists():
            return collide
        counter += 1
