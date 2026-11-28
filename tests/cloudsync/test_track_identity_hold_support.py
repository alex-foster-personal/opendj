"""Shared helpers for CLOUDSYNC-07 hold-back and identity-remap tests.

[if] an unidentifiable track has a multi-batch remap [then] it holds local, lands, [else stop].
"""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from apps.sync_hub import protocol
from tests.cloudsync.test_hub_sync import _DEV_A, _T0
from tests.cloudsync.test_track_identity_collapse import _values

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

_LOSER = "trk-silver-dup"
_SURVIVOR = "trk-silver-keep"
_PLAYLIST = "pl-afro-latin"


def _incoming_playlist(
    conn: sqlite3.Connection,
    *,
    playlist_id: str,
    name: str,
    members: tuple[str, ...],
    updated_at: str,
    origin: str,
) -> protocol.RowChange:
    values = _values(
        conn,
        "playlists",
        playlist_id=playlist_id,
        name=name,
        vendor="open-dj",
        vendor_pl_id=playlist_id,
        created_at=_T0,
        updated_at=updated_at,
        origin_device_id=origin,
        deleted_at=None,
        forbid_duplicates=0,
        kind="playlist",
    )
    member_columns = protocol.table_columns(conn, protocol.MEMBERSHIP_TABLE)
    bundle: list[dict[str, Any]] = []
    for position, stable_id in enumerate(members):
        row: dict[str, Any] = dict.fromkeys(member_columns)
        row.update(
            {
                "playlist_id": playlist_id,
                "stable_id": stable_id,
                "position": position,
                "updated_at": updated_at,
                "origin_device_id": origin,
            }
        )
        bundle.append({column: row[column] for column in member_columns})
    return protocol.RowChange(
        table="playlists",
        pk=(playlist_id,),
        values=values,
        members=tuple(bundle),
    )


def _membership_ids(conn: sqlite3.Connection, playlist_id: str) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? ORDER BY position",
            (playlist_id,),
        )
    ]
