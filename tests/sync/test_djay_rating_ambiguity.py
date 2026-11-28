"""SYNC-12984: djay rating writes refuse ambiguous duplicate rating fields.

[if] a TSAF blob holds more than one candidate rating field [then] no rating write happens, [else stop].
"""

from __future__ import annotations

import sqlite3
import struct
from pathlib import Path

import pytest

from apps.shared.djay_db import (
    AmbiguousRatingFieldError,
    extract_schema_indexed_uint8,
    locate_rating_value_offset,
    read_rating_value_from_tsaf,
)
from apps.sync.apply_ratings import _read_djay_rating, _write_djay_rating
from apps.sync.djay_writer import patch_rating
from apps.sync.safety import SafetyAbort

pytestmark = pytest.mark.requirement("SYNC-12984")

_TRAIL = b"\x0b\x05\x00\x00"


def _schema_blob(body: bytes) -> bytes:
    """Build synthesized TSAF with schema ``[uuid, rating, colorIndex]`` (rating idx 1)."""
    names = b"\x08uuid\x00\x08rating\x00\x08colorIndex\x00"
    head = b"TSAF" + b"\x00" * 4 + struct.pack("<I", 3) + b"\x00" * 4
    return head + b"\x08uuid\x00" + b"\x0b" + struct.pack("<I", 3) + names + body + _TRAIL


def _legacy_blob(body: bytes) -> bytes:
    """Build synthesized schema-less TSAF with a legacy tail rating marker."""
    return b"TSAF" + b"\x00" * 12 + body + _TRAIL


def test_unique_schema_indexed_rating_is_patched_not_the_tail_lookalike() -> None:
    """[if] one schema-indexed rating field [then] only its byte changes, colorIndex stays, [else stop]."""
    # colorIndex (idx 2) sits first, so a naive tail scan would take it as the rating.
    blob = _schema_blob(b"\x0f\x03\x05\x02" + b"\x0f\x04\x05\x01")
    new = patch_rating(blob, 2)
    assert extract_schema_indexed_uint8(new, "rating") == 2
    assert extract_schema_indexed_uint8(new, "colorIndex") == 3
    assert len(new) == len(blob)


def test_two_schema_indexed_rating_candidates_refuse_the_write() -> None:
    """[if] two conflicting schema-indexed rating candidates [then] the patch raises, [else stop]."""
    blob = _schema_blob(b"\x0f\x04\x05\x01" + b"\x0f\x02\x05\x01")
    with pytest.raises(AmbiguousRatingFieldError):
        locate_rating_value_offset(blob)
    with pytest.raises(AmbiguousRatingFieldError):
        patch_rating(blob, 5)


def test_legacy_blob_with_one_tail_marker_is_patched() -> None:
    """[if] a legacy blob has exactly one tail rating marker [then] its value is replaced, [else stop]."""
    blob = _legacy_blob(b"\x0f\x03\x08rating\x00")
    offset = locate_rating_value_offset(blob)
    assert offset is not None and blob[offset] == 3
    new = patch_rating(blob, 5)
    assert new[offset] == 5
    assert len(new) == len(blob)


def test_legacy_blob_with_two_tail_markers_refuses_the_write() -> None:
    """[if] a legacy blob has two tail rating lookalikes [then] the patch raises, [else stop]."""
    blob = _legacy_blob(b"\x0f\x03\x08rating\x00\x0f\x02\x08playCount\x00")
    with pytest.raises(AmbiguousRatingFieldError):
        patch_rating(blob, 4)


@pytest.mark.requirement("SYNC-16056")
def test_schema_indexed_read_ignores_color_index_lookalike(tmp_path: Path) -> None:
    """[if] colorIndex precedes schema rating [then] read returns rating not color, [else stop]."""
    blob = _schema_blob(b"\x0f\x03\x05\x02" + b"\x0f\x04\x05\x01")
    assert read_rating_value_from_tsaf(blob) == 4
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    assert _read_djay_rating(db, "u1") == 4


@pytest.mark.requirement("SYNC-16056")
@pytest.mark.parametrize("expected_prior", [4, 3])
def test_stale_expected_prior_refuses_when_real_rating_changed(tmp_path: Path, expected_prior: int) -> None:
    """[if] rating changes while color stays [then] stale writes preserve bytes, [else stop]."""
    original = _schema_blob(b"\x0f\x03\x05\x02" + b"\x0f\x04\x05\x01")
    assert read_rating_value_from_tsaf(original) == 4
    # Reproduce PRRT_kwDOSEvNd8641u76 using the real patcher for the intervening edit.
    blob = patch_rating(original, 5)
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    with pytest.raises(SafetyAbort, match="stale ratings diff"):
        _write_djay_rating(db, "u1", 3, expected_prior=expected_prior)
    with sqlite3.connect(db) as con:
        (stored,) = con.execute("SELECT data FROM database2 WHERE key = 'u1'").fetchone()
    assert stored == blob


@pytest.mark.requirement("SYNC-16056")
def test_expected_prior_matches_schema_rating_allows_write(tmp_path: Path) -> None:
    """[if] expected_prior matches schema rating [then] only rating byte changes, [else stop]."""
    blob = _schema_blob(b"\x0f\x03\x05\x02" + b"\x0f\x04\x05\x01")
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    assert _write_djay_rating(db, "u1", 2, expected_prior=4) is True
    with sqlite3.connect(db) as con:
        (stored,) = con.execute("SELECT data FROM database2 WHERE key = 'u1'").fetchone()
    assert extract_schema_indexed_uint8(stored, "rating") == 2
    assert extract_schema_indexed_uint8(stored, "colorIndex") == 3


def test_apply_ratings_skips_ambiguous_blob_without_writing(tmp_path: Path) -> None:
    """[if] the stored blob is ambiguous [then] the write returns False and leaves the row, [else stop]."""
    blob = _schema_blob(b"\x0f\x04\x05\x01" + b"\x0f\x02\x05\x01")
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    assert _write_djay_rating(db, "u1", 5) is False
    with sqlite3.connect(db) as con:
        (stored,) = con.execute("SELECT data FROM database2 WHERE key = 'u1'").fetchone()
    assert stored == blob


@pytest.mark.requirement("SYNC-16056")
@pytest.mark.parametrize(
    "blob",
    [
        pytest.param(None, id="null"),
        pytest.param(_schema_blob(b"\x0f\x04\x05\x01\x0f\x02\x05\x01"), id="duplicate-schema"),
        pytest.param(_legacy_blob(b"\x0f\x03\x08rating\x00\x0f\x02"), id="duplicate-legacy"),
        pytest.param(_legacy_blob(b"\x0f\x00\x08rating\x00\x0f\x02\x08rating\x00"), id="duplicate-zero"),
        pytest.param(_schema_blob(b"\x0f\x06\x05\x01"), id="invalid-schema"),
        pytest.param(_legacy_blob(b"\x0f\x06\x08rating\x00"), id="invalid-legacy"),
        pytest.param(_legacy_blob(b"\x08uuid\x00\x0f\xff\x08rating\x00"), id="invalid-with-uuid"),
        pytest.param(_legacy_blob(b"\x08rating\x00"), id="missing-value"),
        pytest.param(_schema_blob(b"\x08rating\x00"), id="schema-body-missing-value"),
        pytest.param(_schema_blob(b"\x0f\x04\x05\x01\x08rating\x00"), id="rated-schema-body-missing-value"),
        pytest.param(_schema_blob(b"\x0f\x04\x08rating"), id="schema-body-truncated-key"),
        pytest.param(_schema_blob(b"\x05\x04\x08rating\x00"), id="schema-body-unknown-value-type"),
        pytest.param(_schema_blob(b"\x0f\x04\x05\x01\x0f\x06\x08rating\x00"), id="rated-schema-invalid-body-value"),
        pytest.param(_legacy_blob(b"\x0f\x06"), id="invalid-anonymous-legacy"),
        pytest.param(_legacy_blob(b"\x0f\xff"), id="unknown-anonymous-legacy"),
        pytest.param(_legacy_blob(b"\x0f"), id="truncated-anonymous-legacy"),
        pytest.param(_legacy_blob(b"\x0f\x06\x08rating"), id="truncated-key"),
        pytest.param(_legacy_blob(b"\x0f\x03\x08rating"), id="truncated-key-valid-value"),
        pytest.param(b"NOPE" + _legacy_blob(b"\x0f\x03")[4:], id="invalid-magic"),
        pytest.param(b"TSAF\x0f\x03\x00", id="truncated-header"),
        pytest.param(_legacy_blob(b"\x0f\x03")[:-4] + b"\xff", id="missing-boundary"),
    ],
)
def test_unreadable_rating_cannot_satisfy_expected_prior(tmp_path: Path, blob: bytes | None) -> None:
    """[if] rating data is ambiguous or unreadable [then] guards refuse unchanged, [else stop]."""
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    if blob is not None:
        assert read_rating_value_from_tsaf(blob) is None
    assert _read_djay_rating(db, "u1") is None
    with pytest.raises(SafetyAbort, match="current unreadable"):
        _write_djay_rating(db, "u1", 4, expected_prior=0)
    assert _write_djay_rating(db, "u1", 4) is False
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT data FROM database2 WHERE key = 'u1'").fetchone()[0] == blob


@pytest.mark.requirement("SYNC-16056")
@pytest.mark.parametrize(
    "blob",
    [
        pytest.param(_legacy_blob(b"\x0f\x00\x08rating\x00"), id="explicit-legacy-zero"),
        pytest.param(_schema_blob(b"\x0f\x00\x05\x01"), id="explicit-schema-zero"),
        pytest.param(_legacy_blob(b""), id="absent-legacy"),
        pytest.param(_schema_blob(b""), id="absent-schema"),
        pytest.param(_schema_blob(b"\x0f\x06\x05\x02"), id="absent-rating-with-color-index"),
        pytest.param(_legacy_blob(b"")[:8] + struct.pack("<I", 15) + _legacy_blob(b"")[12:], id="header-not-rating"),
    ],
)
def test_unrated_values_support_guarded_round_trip(tmp_path: Path, blob: bytes) -> None:
    """[if] unrated data is valid [then] zero guards and rating round trips succeed, [else stop]."""
    db = tmp_path / "MediaLibrary.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute("INSERT INTO database2 VALUES ('mediaItemUserData', 'u1', ?)", (blob,))
    assert read_rating_value_from_tsaf(blob) == 0
    assert _write_djay_rating(db, "u1", 0, expected_prior=0)
    assert _write_djay_rating(db, "u1", 4, expected_prior=0)
    assert _read_djay_rating(db, "u1") == 4
    assert _write_djay_rating(db, "u1", 0, expected_prior=4)
    assert _read_djay_rating(db, "u1") == 0
    assert _write_djay_rating(db, "u1", 5, expected_prior=0)
    assert _read_djay_rating(db, "u1") == 5
    if locate_rating_value_offset(blob) is not None:
        assert patch_rating(blob, 0) == blob
        assert len(patch_rating(patch_rating(blob, 4), 0)) == len(blob)
