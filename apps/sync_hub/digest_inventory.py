"""Fail-closed validation for absence-based recovery inventories."""

from __future__ import annotations

import re
from typing import Any

from apps.sync_hub import sync_set
from apps.sync_hub.protocol_common import encode_row_pk
from apps.sync_hub.transport import SyncTransportError


def validate_page(table: str, payload: dict[str, Any]) -> None:
    """Reject malformed rows/cursors before any key can prove absence."""
    rows = payload.get("rows")
    if not isinstance(rows, list) or len(rows) > 500 or "next_cursor" not in payload:
        raise SyncTransportError(f"invalid recovery inventory page for {table}")
    for item in rows:
        _validate_row(table, item)
    cursor = payload["next_cursor"]
    if len(rows) == 500 and cursor is None:
        raise SyncTransportError(f"incomplete recovery inventory page for {table}")
    if cursor is not None and (not rows or cursor != encode_row_pk(rows[-1]["pk"])):
        raise SyncTransportError(f"invalid recovery inventory cursor for {table}")


def _validate_row(table: str, item: Any) -> None:
    """Validate key arity and content digest; no malformed row may be skipped."""
    if not isinstance(item, dict):
        raise SyncTransportError(f"invalid recovery inventory row for {table}")
    pk, digest = item.get("pk"), item.get("canonical_hex")
    arity = len(sync_set.spec_for(table).pk)
    if not isinstance(pk, list) or len(pk) != arity or not all(isinstance(v, str) for v in pk):
        raise SyncTransportError(f"invalid recovery inventory key for {table}")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise SyncTransportError(f"invalid recovery inventory digest for {table}")
