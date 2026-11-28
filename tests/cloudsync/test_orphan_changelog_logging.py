"""Orphaned changelog entries are reported once per new set, not once per entry per round.

Silver, Tue 3 to Fri 13 Nov 2026: 249 ``local_changelog`` entries left by
deleted ``spotify-pending:*`` tracks logged one ERROR each on every sync
round, 75,472 lines in seven days, burying every real error. The skip is
right (round 2 finding 4a); the volume was not. Each test pairs the quiet
direction with the control that a CHANGED set, or the round result, still
says so.

[if] the same orphaned entries recur across rounds [then] ERROR is logged once per process, [else stop].
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import sync_stamp
from apps.sync_hub import client, orphan_log, service
from apps.sync_hub.engine_changes import spoke_push
from apps.sync_hub.engine_watermark import Watermark, read_watermark
from tests.cloudsync.test_hub_sync import _DEV_A, _T0, _insert_track, _open, _sync, _TestClientTransport

pytestmark = pytest.mark.requirement("SYNC-14943")

_SYNCED = Watermark(peer="hub-1", last_push_seq=0, last_sync_at=_T0)


@pytest.fixture(autouse=True)
def _fresh_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing reported yet, and no hub flag from the developer's shell."""
    orphan_log.reset_for_tests()
    monkeypatch.delenv("MDT_IS_HUB", raising=False)


@pytest.fixture
def spoke(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = _open(tmp_path / "spoke")
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def hub(tmp_path: Path) -> Iterator[_TestClientTransport]:
    hub_dir = tmp_path / "hub"
    app = FastAPI()
    app.state.state_db_path = str(client.state_db_path(hub_dir))
    app.state.sync_hub_data_dir = str(hub_dir)
    app.state.sync_hub_machine_name = "hub"
    app.include_router(service.router, prefix="/api/v1")
    with TestClient(app) as http:
        yield _TestClientTransport(http)


def _orphan(conn: sqlite3.Connection, *stable_ids: str) -> None:
    """Changelog entries for ``tracks`` rows that do not exist (a hard delete's leftovers)."""
    with sync_stamp.stamped_transaction(conn):
        for stable_id in stable_ids:
            sync_stamp.stamp_and_log(conn, "tracks", (stable_id,), _DEV_A)


def _pending(start: int, count: int) -> list[str]:
    return [f"spotify-pending:{index:04d}" for index in range(start, start + count)]


def _records(caplog: pytest.LogCaptureFixture, level: int) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.levelno == level and "no longer exist" in record.getMessage()]


def test_249_orphans_log_one_error_with_the_count_and_three_samples(
    spoke: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a round meets 249 orphaned entries [then] one ERROR names 249 and at most 3 sample keys, [else stop]."""
    _orphan(spoke, *_pending(0, 249))
    with caplog.at_level(logging.DEBUG, logger="apps.sync_hub.engine"):
        spoke_push(spoke, watermark=_SYNCED)
    errors = _records(caplog, logging.ERROR)
    assert len(errors) == 1, "if a round logs one ERROR per orphaned entry, the flood is back"
    message = errors[0].getMessage()
    assert "249 entries" in message, "if the ERROR does not count the orphans, the volume is hidden"
    assert 1 <= message.count("spotify-pending:") <= orphan_log.EXAMPLES_PER_REPORT


def test_the_same_orphans_next_round_log_only_debug(
    spoke: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] the next round meets the same orphans in the same process [then] no new ERROR, one DEBUG line, [else stop]."""
    _orphan(spoke, *_pending(0, 249))
    spoke_push(spoke, watermark=_SYNCED)
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="apps.sync_hub.engine"):
        spoke_push(spoke, watermark=_SYNCED)
    assert _records(caplog, logging.ERROR) == [], "if an unchanged orphan set repeats at ERROR, every round floods"
    debug = _records(caplog, logging.DEBUG)
    assert len(debug) == 1 and "249 entries" in debug[0].getMessage()


def test_a_new_orphan_logs_one_error_again_with_the_new_count(
    spoke: sqlite3.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] a new orphan appears [then] the next round logs one ERROR again with the new count, [else stop]."""
    _orphan(spoke, *_pending(0, 249))
    spoke_push(spoke, watermark=_SYNCED)
    spoke_push(spoke, watermark=_SYNCED)
    _orphan(spoke, "spotify-pending:new")
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="apps.sync_hub.engine"):
        spoke_push(spoke, watermark=_SYNCED)
    errors = _records(caplog, logging.ERROR)
    assert len(errors) == 1, "if a NEW orphan does not log at ERROR, a fresh hard delete goes unseen"
    assert "250 entries" in errors[0].getMessage()
    assert "spotify-pending:new" in errors[0].getMessage(), "if the sample omits the new key, nobody can find it"


def test_the_round_result_reports_skipped_orphans_while_the_log_is_quiet(
    hub: _TestClientTransport, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] any round skips orphans [then] the round result still reports the skipped count, [else stop]."""
    data_dir = tmp_path / "spoke-a"
    conn = _open(data_dir)
    try:
        _insert_track(conn, "trk-kept", title="kept", updated_at=_T0, origin=_DEV_A)
    finally:
        conn.close()
    first = _sync(data_dir, hub, "spoke-a")
    assert first.orphaned == 0, "if a clean library reports orphans, the count is noise"

    conn = _open(data_dir)
    try:
        for stable_id in ("trk-gone-1", "trk-gone-2"):
            _insert_track(conn, stable_id, title="gone", updated_at=_T0, origin=_DEV_A)
            conn.execute("DELETE FROM tracks WHERE stable_id = ?", (stable_id,))
        spoke_push(conn, watermark=read_watermark(conn, first.hub_machine_id))
    finally:
        conn.close()

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="apps.sync_hub.engine"):
        result = _sync(data_dir, hub, "spoke-a")
    assert _records(caplog, logging.ERROR) == [], "if the already-reported pair repeats at ERROR, the flood is back"
    assert result.orphaned == 2, "if the quiet log also drops the count, the round result hides the orphans"
