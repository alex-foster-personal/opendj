"""Serve user scalar values after cached and source-selected analysis (#7880).

Only scalar tempo, key and energy are replaced. Beat times, cue times, key segments and
stored analysis remain the original timeline. The caller supplies a fresh
read-time payload, so reverting restores the selected source on the next read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from apps.shared.state.user_values import user_values_for

from .own_lane_store import state_conn_ro


def apply_user_values(payload: dict[str, Any], stable_id: str, state_db_path: Path | None) -> dict[str, Any]:
    conn = state_conn_ro(state_db_path)
    if conn is None:
        return payload
    try:
        own = user_values_for(conn, [stable_id]).get(stable_id, {})
    finally:
        conn.close()
    if "bpm" in own:
        # Copy the block rather than changing the cached nested dictionary.
        payload["beatgrid"] = {**payload.get("beatgrid", {}), "bpm": float(own["bpm"])}
    if "key" in own:
        payload["key"], payload["key_source"] = own["key"], "edit"
    if "energy" in own:
        payload["energy_level"], payload["energy_source"] = own["energy"], "user"
    return payload
