"""Short hex identifiers for pins, replies, and attachments."""

from __future__ import annotations

import uuid

SHORT_HEX_ID_LENGTH = 12


def new_short_hex_id() -> str:
    return uuid.uuid4().hex[:SHORT_HEX_ID_LENGTH]


__all__ = ["SHORT_HEX_ID_LENGTH", "new_short_hex_id"]
