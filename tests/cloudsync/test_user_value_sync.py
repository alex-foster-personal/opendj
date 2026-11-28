"""Your own track field values converge on the last writer across machines (issue #7880).

[if] two machines' edits to one (track, field) do not converge on the last writer [then ⛔️]

[if] two machines edit one field [then] the last writer wins, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.shared.state import user_values
from apps.shared.state.events import FakeEventBus
from apps.shared.state.writer import StateWriter
from apps.sync_hub import engine_identity
from tests.cloudsync.test_hub_sync import (
    _DEV_A,
    _T0,
    _insert_track,
    _open,
    _sync,
    _TestClientTransport,
)
from tests.cloudsync.test_hub_sync import (
    hub as hub,  # noqa: PLC0414 -- pytest fixture export
)
from tests.cloudsync.test_hub_sync import (
    hub_dir as hub_dir,  # noqa: PLC0414 -- pytest fixture export
)
from tests.cloudsync.test_hub_sync import (
    spoke_a as spoke_a,  # noqa: PLC0414 -- pytest fixture export
)
from tests.cloudsync.test_hub_sync import (
    spoke_b as spoke_b,  # noqa: PLC0414 -- pytest fixture export
)

pytestmark = pytest.mark.requirement("LIBM-16964")

TRACK = "track-1"


def _writer(data_dir: Path, at: datetime, actor: str) -> tuple[StateWriter, sqlite3.Connection]:
    conn = _open(data_dir)
    return StateWriter(conn, bus=FakeEventBus(), clock=lambda: at, actor=actor), conn


def _set_genre(data_dir: Path, value: str, at: datetime, actor: str) -> None:
    writer, conn = _writer(data_dir, at, actor)
    try:
        user_values.set_user_value(writer, actor, track_id=TRACK, field="genre", value=value, set_by=actor)
    finally:
        writer.close()
        conn.close()


def _revert_genre(data_dir: Path, at: datetime, actor: str) -> None:
    writer, conn = _writer(data_dir, at, actor)
    try:
        user_values.revert_user_value(writer, actor, track_id=TRACK, field="genre")
    finally:
        writer.close()
        conn.close()


def _effective_genre(data_dir: Path) -> object:
    conn = _open(data_dir)
    try:
        row = conn.execute(
            "SELECT value_json FROM track_effective WHERE stable_id = ? AND field_name = 'genre'", (TRACK,)
        ).fetchone()
        return None if row is None else json.loads(row[0])
    finally:
        conn.close()


def _round(hub: _TestClientTransport, spoke_a: Path, spoke_b: Path) -> None:
    _sync(spoke_a, hub, "spoke-a")
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")


def test_two_machines_converge_on_the_later_writer_and_a_later_revert(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
) -> None:
    conn = _open(spoke_a)
    try:
        _insert_track(conn, TRACK, title="Track", updated_at=_T0, origin=_DEV_A)
    finally:
        conn.close()
    _round(hub, spoke_a, spoke_b)

    # B writes later in wall time but syncs first: A's earlier write must still lose.
    _set_genre(spoke_b, "Later", datetime(2026, 11, 25, 11, tzinfo=UTC), "machine-b")
    _set_genre(spoke_a, "Earlier", datetime(2026, 11, 25, 10, tzinfo=UTC), "machine-a")
    _sync(spoke_b, hub, "spoke-b")
    _round(hub, spoke_a, spoke_b)
    assert {str(_effective_genre(path)) for path in (hub_dir, spoke_a, spoke_b)} == {"Later"}, (
        "if two machines' edits to one (track, field) do not converge on the last writer then broken"
    )

    _revert_genre(spoke_a, datetime(2026, 11, 25, 12, tzinfo=UTC), "machine-a")
    _round(hub, spoke_a, spoke_b)
    assert {_effective_genre(path) for path in (hub_dir, spoke_a, spoke_b)} == {None}, (
        "if a later revert does not reach every machine then broken"
    )


def test_collapsing_two_tracks_that_both_hold_a_value_keeps_the_survivors(spoke_a: Path) -> None:
    """[if] an identity remap meets one field set on both tracks [then] the survivor's value stays, [else stop]."""
    conn = _open(spoke_a)
    try:
        for stable_id, values in (("loser", {"title": "L", "genre": "LG"}), ("survivor", {"title": "S"})):
            _insert_track(conn, stable_id, title=stable_id, updated_at=_T0, origin=_DEV_A)
            for field, value in values.items():
                conn.execute(
                    "INSERT INTO track_user_value(track_id, field, value_json, set_at, set_by, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, 'test', ?, ?)",
                    (stable_id, field, json.dumps(value), _T0, _T0, _T0),
                )
        engine_identity.remap_track_children(conn, "loser", "survivor")
        rows = conn.execute("SELECT track_id, field, value_json FROM track_user_value ORDER BY field").fetchall()
        assert [tuple(row) for row in rows] == [("survivor", "genre", '"LG"'), ("survivor", "title", '"S"')]
    finally:
        conn.close()
