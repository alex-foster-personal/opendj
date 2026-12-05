"""Metadata indexing leaves unrelated faults alone and quarantines matched ones.

[if] metadata finds a faulty candidate [then] only that comparison is held, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.sync_hub import client, engine
from apps.sync_hub.client_hello import say_hello
from apps.sync_hub.client_sync_preview import publish_forecast
from apps.sync_hub.sync_timing import PhaseTimer
from tests.cloudsync.test_hub_sync import _sync, _TestClientTransport
from tests.cloudsync.test_track_identity_collapse import _open_hub
from tests.cloudsync.test_track_metadata_identity import _seed, _track

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

_BAD_STAMP = "not-a-timestamp"


@pytest.mark.parametrize("matching", [False, True])
@pytest.mark.parametrize("target", ["hub", "spoke"])
def test_metadata_apply_quarantines_only_matching_stamp_faults(
    tmp_path: Path,
    matching: bool,
    target: str,
) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn, "faulty", title="Song (Original Mix)" if matching else "Other Song")
        conn.execute("UPDATE tracks SET updated_at = ? WHERE stable_id = 'faulty'", (_BAD_STAMP,))
        apply = engine.hub_apply if target == "hub" else engine.spoke_apply
        outcome = apply(conn, [_track(conn, "incoming")])
        assert outcome.quarantined == int(matching)
        assert outcome.accepted == int(not matching)
        assert outcome.identity_conflicts == 0
        assert [(fault.table, fault.column, fault.value) for fault in outcome.faults] == (
            [("tracks", "updated_at", _BAD_STAMP)] if matching else []
        )
        assert conn.execute("SELECT updated_at FROM tracks WHERE stable_id = 'faulty'").fetchone() == (_BAD_STAMP,)
        assert conn.execute("SELECT COUNT(*) FROM tracks WHERE stable_id = 'incoming'").fetchone()[0] == int(
            not matching
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


@pytest.mark.parametrize("matching", [False, True])
def test_real_forecast_handles_local_metadata_stamp_faults(
    spoke_a: Path,
    spoke_b: Path,
    hub: _TestClientTransport,
    matching: bool,
) -> None:
    source = state_db.open_rw(client.state_db_path(spoke_a))
    try:
        _seed(source, "incoming")
    finally:
        source.close()
    _sync(spoke_a, hub, "source")
    conn = state_db.open_rw(client.state_db_path(spoke_b))
    try:
        _seed(conn, "faulty", title="Song (Original Mix)" if matching else "Other Song")
        conn.execute("UPDATE tracks SET updated_at = ? WHERE stable_id = 'faulty'", (_BAD_STAMP,))
        hello = say_hello(hub, conn, spoke_b, "receiver", PhaseTimer())
        before = tuple(conn.iterdump())
        report = publish_forecast(
            hub,
            conn,
            spoke_b,
            hello.machine_id,
            engine.Watermark(peer=hello.hub_machine_id),
            generation=hello.hub_generation,
            hub_seq=hello.hub_seq,
            reason=("first_sync", "known"),
            previous_sync_at=None,
        )
        assert report.status == "complete"
        assert report.held == int(matching)
        assert report.adds == int(not matching)
        assert report.collapses == 0
        assert tuple(conn.iterdump()) == before
    finally:
        conn.close()
