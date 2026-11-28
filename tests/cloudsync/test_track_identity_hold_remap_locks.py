"""Bounded remap batches and write-lock retry behaviour (issue #3251).

[if] an unidentifiable track has a multi-batch remap [then] it holds local, lands, [else stop].
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from apps.shared.state import db as state_db
from apps.sync_hub import client, engine_identity_map
from apps.sync_hub.engine_identity_map import (
    IDENTITY_REMAP_BATCH_ROWS,
    REMAP_TABLE,
    ensure_identity_remap_table,
    prepare_spoke_identity,
)
from tests.cloudsync.test_hub_sync import _DEV_A, _T0, _T1
from tests.cloudsync.test_track_identity_collapse import (
    _HASH_A,
    _insert_identified_track,
    _insert_location,
    _track_ids,
)
from tests.cloudsync.test_track_identity_hold_support import _LOSER, _SURVIVOR

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")


def test_prepare_spoke_identity_commits_large_backlog_in_bounded_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[Criterion 2] A 900+ row remap backlog commits in chunks of at most
    ``IDENTITY_REMAP_BATCH_ROWS``, never as one transaction spanning the
    whole backlog. This matches the live Air spoke's shape: 905 hub rows,
    only 168 ever landed locally under the old one-transaction remap."""
    conn = state_db.open_rw(client.state_db_path(tmp_path / "spoke"))
    try:
        ensure_identity_remap_table(conn)
        pair_count = IDENTITY_REMAP_BATCH_ROWS * 4 + 50
        conn.executemany(
            f"INSERT INTO {REMAP_TABLE}(loser_pk, survivor_pk) VALUES (?, ?)",
            [(f"trk-loser-{i}", f"trk-survivor-{i}") for i in range(pair_count)],
        )
        conn.commit()

        seen_batches: list[int] = []
        original = engine_identity_map._commit_remap_batch

        def _spy(
            conn: sqlite3.Connection,
            batch: object,
            *,
            batch_index: int,
            batch_count: int,
        ) -> None:
            seen_batches.append(len(batch))  # type: ignore[arg-type]
            original(conn, batch, batch_index=batch_index, batch_count=batch_count)

        monkeypatch.setattr(engine_identity_map, "_commit_remap_batch", _spy)
        # These bare remap rows own no child rows, so STATE-19 would skip them
        # all. Model a backlog whose losers all still have children to move.
        monkeypatch.setattr(engine_identity_map, "losers_with_children", lambda _conn, losers: set(losers))

        assert prepare_spoke_identity(conn) == pair_count
        assert seen_batches == [IDENTITY_REMAP_BATCH_ROWS] * 4 + [50], (
            f"expected four full batches and one partial batch, got {seen_batches}"
        )
    finally:
        conn.close()


def _hold_write_lock(
    db_path: Path,
    *,
    ready: threading.Event,
    release: threading.Event,
    errors: list[BaseException],
) -> None:
    """Second writer on the same process: take the write lock and sit on it
    until ``release`` fires. Models issue #3251's confirmed root cause --
    one process, several writable sqlite3 connections, one blocking another
    -- rather than a second OS process."""
    try:
        holder = sqlite3.connect(str(db_path), timeout=30, isolation_level=None, check_same_thread=False)
        try:
            holder.execute("BEGIN IMMEDIATE")
            ready.set()
            release.wait(timeout=10)
            holder.execute("ROLLBACK")
        finally:
            holder.close()
    except BaseException as exc:  # noqa: BLE001 - surfaced via `errors` in the test thread
        errors.append(exc)
        ready.set()


def _seed_one_remap_pair(conn: sqlite3.Connection) -> None:
    """One real loser/survivor pair with a location, so
    ``remap_track_children`` genuinely writes rows (not a no-op update)."""
    _insert_identified_track(
        conn,
        _LOSER,
        title="older copy",
        content_hash=_HASH_A,
        updated_at=_T0,
        origin=_DEV_A,
        file_path="/Silver/a.mp3",
    )
    _insert_identified_track(
        conn,
        _SURVIVOR,
        title="newer copy",
        content_hash=_HASH_A,
        updated_at=_T1,
        origin=_DEV_A,
        file_path="/Silver/b.mp3",
    )
    _insert_location(
        conn,
        location_id="loc-loser",
        stable_id=_LOSER,
        file_path="/Silver/a.mp3",
        updated_at=_T0,
        origin=_DEV_A,
    )
    conn.commit()


def test_prepare_spoke_identity_retries_past_a_transient_lock_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[Criterion 1] A second writer in this process holds the write lock
    past busy_timeout; ``prepare_spoke_identity`` retries with backoff and
    the remap completes, instead of raising out of ``run_sync`` and
    zeroing the round. The retry hook (patched ``_sleep``) releases the
    holder deterministically instead of racing a real clock."""
    db_path = client.state_db_path(tmp_path / "spoke")
    conn = state_db.open_rw(db_path)
    conn.execute("PRAGMA busy_timeout = 200")
    try:
        _seed_one_remap_pair(conn)

        ready = threading.Event()
        release = threading.Event()
        holder_errors: list[BaseException] = []
        holder = threading.Thread(
            target=_hold_write_lock,
            args=(db_path,),
            kwargs={"ready": ready, "release": release, "errors": holder_errors},
        )
        holder.start()
        assert ready.wait(timeout=5), "holder never acquired the write lock"
        assert not holder_errors, f"holder thread failed to start: {holder_errors}"

        released_on_retry = False

        def _release_then_continue(_seconds: float) -> None:
            nonlocal released_on_retry
            released_on_retry = True
            release.set()

        monkeypatch.setattr(engine_identity_map, "_sleep", _release_then_continue)

        assert prepare_spoke_identity(conn) == 1
        holder.join(timeout=5)
        assert not holder.is_alive(), "holder thread did not release in time"
        assert not holder_errors, f"holder thread failed: {holder_errors}"
        assert released_on_retry, "prepare_spoke_identity never retried"

        assert _track_ids(conn) == {_LOSER, _SURVIVOR}
        assert (
            conn.execute(
                "SELECT stable_id FROM track_locations WHERE location_id = ?",
                ("loc-loser",),
            ).fetchone()[0]
            == _SURVIVOR
        )
    finally:
        conn.close()


def test_prepare_spoke_identity_names_the_lock_holder_when_retries_exhaust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[Criterion 3] When the remap genuinely cannot proceed after its
    retries (the holder never releases), the failure names the lock holder
    and the operation via ``StateStoreBusyError``, with a stable
    ``STATE_DB_BUSY:`` prefix a status consumer can grep for -- distinct
    from a digest-mismatch message, not the two alternating."""
    db_path = client.state_db_path(tmp_path / "spoke")
    conn = state_db.open_rw(db_path)
    conn.execute("PRAGMA busy_timeout = 200")
    try:
        _seed_one_remap_pair(conn)

        ready = threading.Event()
        release = threading.Event()
        holder_errors: list[BaseException] = []
        holder = threading.Thread(
            target=_hold_write_lock,
            args=(db_path,),
            kwargs={"ready": ready, "release": release, "errors": holder_errors},
        )
        holder.start()
        assert ready.wait(timeout=5), "holder never acquired the write lock"
        assert not holder_errors, f"holder thread failed to start: {holder_errors}"

        # Never releases: retries must exhaust. No real sleeping either.
        monkeypatch.setattr(engine_identity_map, "_sleep", lambda _seconds: None)

        with pytest.raises(state_db.StateStoreBusyError) as excinfo:
            prepare_spoke_identity(conn)
        message = str(excinfo.value)
        assert message.startswith("STATE_DB_BUSY:")
        assert "prepare_spoke_identity" in message
        assert "batch 1/1" in message
        assert "this same process" in message
    finally:
        release.set()
        holder.join(timeout=5)
        assert not holder_errors, f"holder thread failed: {holder_errors}"
        conn.close()


def test_prepare_spoke_identity_does_not_report_a_nested_transaction_as_a_busy_lock(
    tmp_path: Path,
) -> None:
    """[Criterion 3, negative] Only real lock contention may read STATE_DB_BUSY.

    Called inside a caller-owned transaction, ``BEGIN IMMEDIATE`` fails with
    ``cannot start a transaction within a transaction``. That is a call-site bug
    (it is exactly the blanket ``_transaction`` wrapper #3251 removed), not a lock
    holder, so it must surface as itself. Labelling it ``STATE_DB_BUSY ...
    self-contention`` sends whoever reads the status chasing a writer that does
    not exist.
    """
    conn = state_db.open_rw(client.state_db_path(tmp_path / "spoke"))
    try:
        _seed_one_remap_pair(conn)
        conn.execute("BEGIN")
        with pytest.raises(sqlite3.OperationalError) as excinfo:
            prepare_spoke_identity(conn)
        assert not isinstance(excinfo.value, state_db.StateStoreBusyError)
        assert "within a transaction" in str(excinfo.value)
        assert "STATE_DB_BUSY" not in str(excinfo.value)
        conn.rollback()

        # POSITIVE CONTROL: the same connection and fixture remap fine outside a
        # caller transaction, so the raise above is about nesting, not the seed.
        assert prepare_spoke_identity(conn) == 1
    finally:
        conn.close()
