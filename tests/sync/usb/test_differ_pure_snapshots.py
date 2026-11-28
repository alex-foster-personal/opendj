"""``diff_snapshots`` verdict branches and schema snapshot ergonomics.

[if] pure differ snapshot mocks run [then] every verdict branch holds, [else stop].
"""

from __future__ import annotations

import pytest

from apps.sync.usb.pioneer import differ

pytestmark = pytest.mark.requirement("CAT-06")

from .test_differ_pure_support import _snap

# --------------------------------------------------------------------------- #
# OneLibrarySchemaSnapshot / OneLibraryTableStats
# --------------------------------------------------------------------------- #


def test_schema_snapshot_table_rows_roundtrip() -> None:
    snap = _snap(rows={"content": 100, "playlist": 5})
    assert snap.table_rows() == {"content": 100, "playlist": 5}
    # distinct_ids defaults to None.
    assert all(t.distinct_ids is None for t in snap.tables)


def test_table_stats_accept_distinct_ids() -> None:
    ts = differ.OneLibraryTableStats(table_name="content", row_count=3, distinct_ids=3)
    assert ts.distinct_ids == 3


# --------------------------------------------------------------------------- #
# diff_snapshots — mode validation
# --------------------------------------------------------------------------- #


def test_diff_snapshots_rejects_unknown_mode() -> None:
    with pytest.raises(ValueError, match="mode must be"):
        differ.diff_snapshots(_snap(), _snap(), mode="nope")  # type: ignore[arg-type]


# --------------------------------------------------------------------------- #
# diff_snapshots — identity mode branches
# --------------------------------------------------------------------------- #


def test_identity_structurally_identical_verdict() -> None:
    left = _snap(rows={"content": 10, "playlist": 2}, playlists=("a", "b"))
    right = _snap(rows={"content": 10, "playlist": 2}, playlists=("a", "b"))
    diff = differ.diff_snapshots(left, right, mode="identity")
    assert diff.verdict == "structurally_identical"
    assert diff.reason == "structurally identical"
    assert diff.playlist_additions == frozenset()
    assert diff.playlist_removals == frozenset()


def test_identity_detects_missing_tables() -> None:
    left = _snap(rows={"content": 10, "playlist": 2})
    right = _snap(rows={"playlist": 2})  # content missing
    diff = differ.diff_snapshots(left, right, mode="identity")
    assert diff.verdict == "unexpected_divergence"
    assert "content" in diff.reason
    assert diff.missing_tables == frozenset({"content"})


def test_identity_detects_row_count_delta() -> None:
    left = _snap(rows={"content": 10, "playlist": 2})
    right = _snap(rows={"content": 12, "playlist": 2})
    diff = differ.diff_snapshots(left, right, mode="identity")
    assert diff.verdict == "unexpected_divergence"
    assert diff.table_deltas["content"] == 2
    assert "row count deltas" in diff.reason


def test_identity_detects_playlist_set_drift() -> None:
    left = _snap(
        rows={"content": 3, "playlist": 1},
        playlists=("alpha",),
    )
    right = _snap(
        rows={"content": 3, "playlist": 1},
        playlists=("beta",),
    )
    diff = differ.diff_snapshots(left, right, mode="identity")
    assert diff.verdict == "unexpected_divergence"
    assert diff.playlist_additions == frozenset({"beta"})
    assert diff.playlist_removals == frozenset({"alpha"})
    assert "playlist set differs" in diff.reason


def test_diff_propagates_snapshot_error() -> None:
    left = _snap(error="reader unavailable")
    right = _snap(rows={"content": 1})
    diff = differ.diff_snapshots(left, right, mode="identity")
    assert diff.verdict == "unexpected_divergence"
    assert "snapshot error" in diff.reason


# --------------------------------------------------------------------------- #
# diff_snapshots — overlay mode branches
# --------------------------------------------------------------------------- #


def test_overlay_expected_delta_verdict() -> None:
    left = _snap(
        rows={"content": 10, "playlist": 2},
        playlists=("a", "b"),
    )
    right = _snap(
        rows={"content": 10, "playlist": 3},
        playlists=("a", "b", "c"),
    )
    diff = differ.diff_snapshots(
        left,
        right,
        mode="overlay",
        expected_playlist_additions=["c"],
    )
    assert diff.verdict == "expected_overlay_delta"
    assert "overlay added 1" in diff.reason


def test_overlay_rejects_when_tables_missing() -> None:
    left = _snap(rows={"content": 1, "playlist": 1})
    right = _snap(rows={"playlist": 1})
    diff = differ.diff_snapshots(left, right, mode="overlay")
    assert diff.verdict == "unexpected_divergence"
    assert "table set differs under overlay" in diff.reason


def test_overlay_rejects_when_playlist_removed() -> None:
    left = _snap(rows={"playlist": 2}, playlists=("a", "b"))
    right = _snap(rows={"playlist": 1}, playlists=("a",))
    diff = differ.diff_snapshots(left, right, mode="overlay")
    assert diff.verdict == "unexpected_divergence"
    assert "must not remove playlists" in diff.reason


def test_overlay_rejects_when_non_playlist_table_changes() -> None:
    left = _snap(rows={"content": 10, "playlist": 2})
    right = _snap(rows={"content": 11, "playlist": 3})
    diff = differ.diff_snapshots(left, right, mode="overlay")
    assert diff.verdict == "unexpected_divergence"
    assert "non-playlist tables changed" in diff.reason


def test_overlay_rejects_wrong_playlist_delta() -> None:
    left = _snap(rows={"playlist": 2}, playlists=("a", "b"))
    right = _snap(rows={"playlist": 4}, playlists=("a", "b", "c", "d"))
    diff = differ.diff_snapshots(
        left,
        right,
        mode="overlay",
        expected_playlist_additions=["c"],  # expecting 1, got 2
    )
    assert diff.verdict == "unexpected_divergence"
    assert "playlist delta" in diff.reason


def test_overlay_rejects_unexpected_additions() -> None:
    left = _snap(rows={"playlist": 1}, playlists=("a",))
    right = _snap(rows={"playlist": 2}, playlists=("a", "d"))
    diff = differ.diff_snapshots(
        left,
        right,
        mode="overlay",
        expected_playlist_additions=["c"],  # same count, different name
    )
    assert diff.verdict == "unexpected_divergence"
    assert "playlist additions" in diff.reason


def test_overlay_accepts_zero_expected_additions() -> None:
    """No expected additions + empty actual → expected_overlay_delta."""
    left = _snap(rows={"playlist": 1}, playlists=("a",))
    right = _snap(rows={"playlist": 1}, playlists=("a",))
    diff = differ.diff_snapshots(left, right, mode="overlay")
    assert diff.verdict == "expected_overlay_delta"
