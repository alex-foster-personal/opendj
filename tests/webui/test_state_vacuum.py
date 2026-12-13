"""STATE-17286: state.db free-page reclaim at engine start."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.webui.server import state_vacuum
from apps.webui.server.state_vacuum import (
    CFG,
    estimated_vacuum_seconds,
    reclaim_free_pages,
    should_vacuum,
)

MB = 1024 * 1024
GB = 1024 * MB
PAGE = 4096


def _pages(nbytes: int) -> int:
    return nbytes // PAGE


def test_owner_case_deferred_by_time_guard():
    # 870,247 pages, 135,996 free: over 15% and 256 MB, but ~3.0 GB live at
    # 58 MB/s is ~51 s, over the 20 s start budget.
    assert estimated_vacuum_seconds(870_247, 135_996, PAGE) > CFG.MAX_START_SECONDS
    assert not should_vacuum(870_247, 135_996, PAGE, 100 * GB, 870_247 * PAGE)


def test_time_estimate_over_limit_skips_under_runs(monkeypatch):
    # 1 GB live + 600 MB free: ~17.7 s at 58 MB/s.
    args = (_pages(1600 * MB), _pages(600 * MB), PAGE, 100 * GB, 1600 * MB)
    assert should_vacuum(*args)
    monkeypatch.setattr(CFG, "MAX_START_SECONDS", 15.0)
    assert not should_vacuum(*args)


def test_deferred_logs_one_warning_line(tmp_path, monkeypatch, caplog):
    db = tmp_path / "state.db"
    _make_db(db)
    monkeypatch.setattr(CFG, "MIN_RECLAIM_BYTES", 1 * MB)
    monkeypatch.setattr(CFG, "MAX_START_SECONDS", 0.0)
    with caplog.at_level("INFO", logger=state_vacuum.__name__):
        assert not reclaim_free_pages(db).ran
    deferred = [r for r in caplog.records if "deferred" in r.getMessage()]
    assert len(deferred) == 1 and "limit 0 s" in deferred[0].getMessage()
    # The engine log keeps WARNING and up only.
    assert deferred[0].levelname == "WARNING"


def test_large_fraction_and_bytes_vacuums():
    assert should_vacuum(_pages(1600 * MB), _pages(600 * MB), PAGE, 10 * GB, 1600 * MB)


def test_fraction_below_threshold_skips():
    assert not should_vacuum(_pages(10 * GB), _pages(1 * GB), PAGE, 100 * GB, 10 * GB)


def test_bytes_below_floor_skips():
    # 50% free but only 100 MB reclaimed.
    assert not should_vacuum(_pages(200 * MB), _pages(100 * MB), PAGE, 100 * GB, 200 * MB)


def test_tiny_db_never_vacuums():
    assert not should_vacuum(10, 9, PAGE, 100 * GB, 10 * PAGE)
    assert not should_vacuum(0, 0, PAGE, 100 * GB, 0)


def test_disk_headroom_required():
    db = 1600 * MB
    args = (_pages(db), _pages(600 * MB), PAGE)
    assert not should_vacuum(*args, int(db * 1.19), db)
    assert should_vacuum(*args, int(db * 1.2) + 1, db)


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, blob BLOB)")
    conn.execute("BEGIN")
    for i in range(3000):
        conn.execute("INSERT INTO t (id, blob) VALUES (?, ?)", (i, bytes([i % 256]) * 10_000))
    conn.execute("COMMIT")
    conn.execute("DELETE FROM t WHERE id >= 100")
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


@pytest.fixture
def low_thresholds(monkeypatch):
    monkeypatch.setattr(CFG, "MIN_RECLAIM_BYTES", 1 * MB)
    monkeypatch.setattr(CFG, "BUSY_MS", 200)


def test_reclaim_shrinks_file_and_keeps_rows(tmp_path, low_thresholds):
    db = tmp_path / "state.db"
    _make_db(db)
    before = db.stat().st_size
    assert before > 25 * MB
    result = reclaim_free_pages(db)
    assert result.ran, result
    after = db.stat().st_size
    assert after < before // 5
    conn = sqlite3.connect(db)
    rows = conn.execute("SELECT id, blob FROM t ORDER BY id").fetchall()
    assert [r[0] for r in rows] == list(range(100))
    assert all(r[1] == bytes([r[0] % 256]) * 10_000 for r in rows)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    conn.close()


def test_below_threshold_does_not_touch_file(tmp_path):
    db = tmp_path / "state.db"
    _make_db(db)
    before = db.stat().st_size
    result = reclaim_free_pages(db)
    assert not result.ran
    assert db.stat().st_size == before


def test_gives_up_when_another_connection_holds_write_lock(tmp_path, low_thresholds):
    db = tmp_path / "state.db"
    _make_db(db)
    before = db.stat().st_size
    holder = sqlite3.connect(db, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT INTO t (id, blob) VALUES (99999, x'00')")
    try:
        result = reclaim_free_pages(db)
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    assert not result.ran
    assert db.stat().st_size == before


def test_missing_file_and_errors_never_raise(tmp_path, monkeypatch):
    assert not reclaim_free_pages(tmp_path / "nope.db").ran

    def boom(_):
        raise OSError("disk full")

    monkeypatch.setattr(state_vacuum, "_reclaim", boom)
    assert not reclaim_free_pages(tmp_path / "x.db").ran
