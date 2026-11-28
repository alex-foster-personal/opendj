"""Shared constants and errors for the Rekordbox <-> djay sync service."""

from __future__ import annotations

MAX_OPS_BEFORE_ABORT = 10_000


class RbDjaySyncError(RuntimeError):
    """Base error with a machine-readable ``code`` for HTTP mapping."""

    code: str = "RB_DJAY_SYNC_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        if code is not None:
            self.code = code
        super().__init__(message)
