"""Library ownership, cache isolation, and sync_from tests.

[if] library or cache isolation regresses [then] these assertions fail, [else stop].
"""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]

import hashlib
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session.peer_usb import PeerUsbError
from apps.b2b_session import peer_usb_cache as cache
from tests.b2b_session.booth_transfer_support import (
    LENDER_ID,
    Lender,
    SID,
    _RecordingWindow,
    _audio,
    _load,
    _transfers,
)


def _library(tmp_path: Path, rows: list[tuple[str, str | None, Path, str | None]]) -> Path:
    db = tmp_path / "state.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE tracks (stable_id TEXT PRIMARY KEY, content_hash TEXT, file_path TEXT, deleted_at TEXT)")
    conn.executemany("INSERT INTO tracks VALUES (?, ?, ?, ?)", [(sid, h, str(p), d) for sid, h, p, d in rows])
    conn.commit()
    conn.close()
    return db


def test_library_owners_reads_the_stored_hash_first(tmp_path: Path) -> None:
    body = _audio(1000)
    sha = hashlib.sha256(body).hexdigest()
    f = tmp_path / "a.mp3"
    f.write_bytes(body)
    db = _library(
        tmp_path, [("s1", f"sha256:{sha}", f, None), ("s2", sha, f, None), ("s3", f"sha256:{sha}", f, "2026-01-01")]
    )
    assert bt.library_owners(db, sha, len(body), tmp_path / "h.db") == ["s1", "s2"]
    assert bt.library_owners(db, "0" * 64, len(body), tmp_path / "h.db") == []


def test_library_owners_hashes_only_unhashed_files_of_the_same_size(tmp_path: Path) -> None:
    body = _audio(1000)
    sha = hashlib.sha256(body).hexdigest()
    same, other = tmp_path / "same.mp3", tmp_path / "other.mp3"
    same.write_bytes(body)
    other.write_bytes(_audio(999, seed=2))
    hcache = tmp_path / "h.db"
    db = _library(tmp_path, [("x-same", None, same, None), ("y-other", None, other, None)])
    assert bt.library_owners(db, sha, len(body), hcache) == ["x-same"]
    hashed = [row[0] for row in sqlite3.connect(hcache).execute("SELECT path FROM file_hashes")]
    assert hashed == [str(same)], "a file of another size is never hashed"


def test_library_owners_without_a_library_is_none(tmp_path: Path) -> None:
    assert bt.library_owners(tmp_path / "missing.db", "0" * 64, 1, tmp_path / "h.db") == []


# ---------------------------------------------------------------- separate caches


def test_booth_reservations_never_count_against_the_borrowed_usb_cache(tmp_path: Path) -> None:
    booth = bt.booth_root(tmp_path)
    usb = cache.cache_root(tmp_path)
    entry = cache.entry_dir(booth, LENDER_ID, SID)
    with cache._admitted(booth, entry, 10_000, 20_000):
        with cache._RESERVE_GUARD:
            assert cache._reserved_remaining(usb, exclude=None) == 0
            assert cache._reserved_remaining(booth, exclude=None) > 0
        assert cache.clear(usb) == 0, "the borrowed-USB cache clears while a booth transfer is in flight"
        with pytest.raises(PeerUsbError) as busy:
            cache.clear(booth)
        assert busy.value.code == "VUSB_DOWNLOAD_IN_PROGRESS"


def test_a_sidecar_with_shifted_boundaries_is_not_trusted(tmp_path: Path) -> None:
    # Same size, same range count, other edges: resuming onto it would write each range's
    # kept bytes at the wrong offsets (mutation round: the bounds check alone let it through).
    part = tmp_path / "audio.part"
    part.write_bytes(b"\0" * 100)
    cache._save_ranges(
        part,
        100,
        [cache._Range(0, 9, 5), cache._Range(10, 49, 5), cache._Range(50, 74, 5), cache._Range(75, 99, 5)],
        "audio/mpeg",
    )
    ranges, media = cache._load_ranges(part, 100, 4)
    assert [(r.start, r.end, r.done) for r in ranges] == [(0, 24, 0), (25, 49, 0), (50, 74, 0), (75, 99, 0)]
    assert media is None


def test_broken_streams_release_their_window_grant(tmp_path: Path, lender: tuple[Lender, str]) -> None:
    # A stream cut mid-request must give back the bytes it was granted and never received, or
    # the window leaks shut and the transfer deadlocks (mutation round finding).
    state, base = lender
    body = _audio(4_000_003)
    state.files[SID] = body
    state.cut_after = 30_000
    window = _RecordingWindow()
    cancel = threading.Event()
    timer = threading.Timer(30.0, cancel.set)
    timer.start()
    try:
        audio = cache.ensure_ranged_audio(
            bt.booth_root(tmp_path),
            LENDER_ID,
            SID,
            peer=lambda: (f"{base}/api/v1/b2b/usb/export/tracks/{SID}/audio", {}),
            sha256=hashlib.sha256(body).hexdigest(),
            size_bytes=len(body),
            max_bytes=10**9,
            control=cache.FetchControl(streams=16, window=window, cancel=cancel),
        )
    finally:
        timer.cancel()
    assert audio.path.read_bytes() == body
    assert window.outstanding == 0


class _FakeBooth:
    """The engine booth's committed log as ``sync_from`` reads it."""

    def __init__(self, epoch: str | None, ops: list[dict[str, Any]], side: str = "joiner") -> None:
        self.epoch, self.ops, self.side = epoch, ops, side
        self.reads: list[int] = []

    def log_since(self, seq: int) -> dict[str, Any]:
        self.reads.append(seq)
        if self.epoch is None:
            return {"epoch": None, "seq": 0, "ops": []}
        return {"epoch": self.epoch, "seq": len(self.ops), "ops": self.ops[seq:]}


def test_sync_from_hands_over_only_new_ops_rereads_on_a_new_epoch_and_closes_with_the_booth(
    tmp_path: Path, lender: tuple[Lender, str]
) -> None:
    _l, base = lender
    transfers = _transfers(tmp_path, base)
    body = _audio(200_000)
    mine = _FakeBooth("e1", [_load(1, "joiner", 3, body)])
    transfers.sync_from(mine)
    assert (transfers.epoch, transfers.seen_seq) == ("e1", 1) and transfers.lends(SID)
    mine.ops.append(_load(2, "joiner", 4, body, sid="other1"))
    transfers.sync_from(mine)
    assert mine.reads[-1] == 1, "only the ops since the last one seen"
    assert transfers.seen_seq == 2 and transfers.lends("other1")
    restarted = _FakeBooth("e2", [_load(1, "joiner", 1, body, sid="third1")])
    transfers.sync_from(restarted)
    assert restarted.reads == [2, 0], "a new epoch re-reads its log from the start"
    assert transfers.epoch == "e2" and transfers.lends("third1") and not transfers.lends(SID), "the old epoch is wiped"
    transfers.sync_from(_FakeBooth(None, []))
    assert (
        transfers.epoch is None and transfers.last_wipe is not None and transfers.last_wipe["reason"] == "booth closed"
    )
    wipes = transfers.wipes
    transfers.sync_from(_FakeBooth(None, []))
    assert transfers.wipes == wipes, "a closed booth read again is not another wipe"
