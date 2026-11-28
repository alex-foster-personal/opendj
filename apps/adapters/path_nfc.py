"""Unicode NFC path keys shared across library adapters."""

from __future__ import annotations

import unicodedata


def nfc(path: str) -> str:
    """The comparison form of a path: Unicode NFC, forward slashes kept."""
    return unicodedata.normalize("NFC", path)


__all__ = ["nfc"]
