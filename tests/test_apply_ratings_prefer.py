"""SYNC-12980: ``apply_ratings --prefer`` settles planned ratings conflicts.

[if] a planned ratings conflict meets ``--prefer`` [then] rb/djay pick the written side and newest writes nothing, [else stop].
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.sync import apply_ratings
from apps.sync.apply_ratings import _plan_rating_targets, live_run

pytestmark = [pytest.mark.requirement("SYNC-12980")]


def _conflict_row(**overrides: str) -> dict[str, str]:
    """Return one planned ``conflict`` row with both sides rated differently."""
    row = {
        "rb_content_id": "10",
        "djay_uuid": "u-10",
        "field": "rating",
        "rb_value": "4",
        "djay_value": "2",
        "resolution": "conflict",
    }
    row.update(overrides)
    return row


def test_prefer_rb_writes_rb_rating_to_djay() -> None:
    """[if] ``--prefer rb`` meets a resolvable conflict row [then] the RB rating is planned for djay [else stop]."""
    targets_rb, targets_djay = _plan_rating_targets([_conflict_row()], None, "rb")
    assert targets_rb == []
    assert targets_djay == [("u-10", 4)]


def test_prefer_djay_writes_djay_rating_to_rb() -> None:
    """[if] ``--prefer djay`` meets a resolvable conflict row [then] the djay rating is planned for RB [else stop]."""
    targets_rb, targets_djay = _plan_rating_targets([_conflict_row()], None, "djay")
    assert targets_rb == [("10", 2)]
    assert targets_djay == []


def test_prefer_newest_without_timestamps_leaves_conflict_unwritten() -> None:
    """[if] ``--prefer newest`` has no timestamp evidence [then] the conflict row is not planned [else stop]."""
    assert _plan_rating_targets([_conflict_row()], None, "newest") == ([], [])


def test_prefer_does_not_override_planned_side() -> None:
    """[if] the plan already resolved a row [then] ``--prefer`` keeps its planned direction [else stop]."""
    row = _conflict_row(resolution="accept_rb")
    assert _plan_rating_targets([row], None, "djay") == ([], [("u-10", 4)])


def test_prefer_skips_conflict_with_unrated_side() -> None:
    """[if] a conflict row has an unrated side [then] ``--prefer`` plans no write [else stop]."""
    row = _conflict_row(djay_value="0")
    assert _plan_rating_targets([row], None, "rb") == ([], [])


def test_live_run_forwards_prefer_to_planning(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] ``live_run`` gets ``prefer=djay`` [then] the conflict reaches the RB writer only [else stop]."""
    seen: dict[str, list[tuple[str, int]]] = {}

    def _fake_rb(targets: list[tuple[str, int]], **_kw: object) -> int:
        """Record RB targets instead of writing."""
        seen["rb"] = targets
        return len(targets)

    def _fake_djay(targets: list[tuple[str, int]], **_kw: object) -> int:
        """Record djay targets instead of writing."""
        seen["djay"] = targets
        return len(targets)

    monkeypatch.setattr(apply_ratings, "_apply_rb_rating_targets", _fake_rb)
    monkeypatch.setattr(apply_ratings, "_apply_djay_rating_targets", _fake_djay)
    rb_db = tmp_path / "rb.db"
    rb_db.write_bytes(b"rb")
    djay_db = tmp_path / "djay.db"
    blob = b"TSAF" + b"\x00" * 12 + b"\x0f\x02\x08rating\x00" + b"\x0b\x05\x00\x00"
    with sqlite3.connect(str(djay_db)) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute(
            "INSERT INTO database2 VALUES ('mediaItemUserData', 'u-10', ?)",
            (blob,),
        )

    class _Content:
        Rating = 4

    class _Query:
        def one(self) -> _Content:
            return _Content()

    class _RB:
        def get_content(self, *, ID: str) -> _Query:
            assert ID == "10"
            return _Query()

        def close(self) -> None:
            pass

    monkeypatch.setattr("apps.shared.rekordbox_db.open_db", lambda _p: _RB())
    monkeypatch.setattr("apps.sync.safety._is_running", lambda _name: False)
    rc = live_run(
        [_conflict_row()],
        rb_db_path=rb_db,
        djay_db_path=djay_db,
        prefer="djay",
    )
    assert rc == 0
    assert seen == {"rb": [("10", 2)]}


@pytest.mark.requirement("SYNC-16056")
def test_prefer_does_not_bypass_stale_selected_row(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """[if] --prefer selects a changed conflict row [then] freshness still refuses it, [else stop]."""
    rb_db = tmp_path / "master.db"
    rb_db.write_bytes(b"rb")
    djay_db = tmp_path / "MediaLibrary.db"
    blob = b"TSAF" + b"\x00" * 12 + b"\x0f\x02\x08rating\x00" + b"\x0b\x05\x00\x00"
    with sqlite3.connect(str(djay_db)) as con:
        con.execute("CREATE TABLE database2 (collection TEXT, key TEXT, data BLOB)")
        con.execute(
            "INSERT INTO database2 VALUES ('mediaItemUserData', 'u-10', ?)",
            (blob,),
        )

    class _Content:
        Rating = 3

    class _Query:
        def one(self) -> _Content:
            return _Content()

    class _RB:
        def get_content(self, *, ID: str) -> _Query:
            return _Query()

    monkeypatch.setattr("apps.shared.rekordbox_db.open_db", lambda _p: _RB())
    monkeypatch.setattr("apps.sync.safety._is_running", lambda _name: False)
    with pytest.raises(apply_ratings.SafetyAbort, match="Rekordbox 10 expected 4, current 3"):
        live_run(
            [_conflict_row()],
            rb_db_path=rb_db,
            djay_db_path=djay_db,
            prefer="rb",
            flag_ok=True,
        )


@pytest.mark.requirement("SYNC-16056")
def test_filtered_and_unresolved_rows_do_not_open_vendor_databases(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """[if] rows are filtered or unresolved [then] live freshness reads no vendor database, [else stop]."""

    def _unexpected_open(_path: Path) -> object:
        raise AssertionError("filtered or unresolved rows must not open Rekordbox")

    monkeypatch.setattr("apps.shared.rekordbox_db.open_db", _unexpected_open)
    rows = [
        _conflict_row(),
        {**_conflict_row(field="comment"), "field": "comment"},
    ]
    assert (
        live_run(
            rows,
            rb_db_path=tmp_path / "missing-rb.db",
            djay_db_path=tmp_path / "missing-djay.db",
            only_tracks={"unselected"},
            flag_ok=True,
        )
        == 0
    )
