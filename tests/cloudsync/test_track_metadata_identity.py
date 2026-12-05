"""Hashless incoming tracks use conservative complete metadata (#16984).

[if] hashless metadata has one compatible match [then] one identity remains, [else stop].
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from apps.sync_hub import engine, protocol
from apps.sync_hub.engine_identity import resolve_track_identity
from apps.sync_hub.track_metadata_identity import MetadataCandidateIndex, metadata_identity
from tests.cloudsync.test_hub_sync import _DEV_B, _T0, _T1, _T2
from tests.cloudsync.test_track_identity_collapse import _open_hub, _values

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")


def _track(
    conn: sqlite3.Connection, pk: str, *, stamp: str = _T1, pending: bool = True, **overrides: object
) -> protocol.RowChange:
    values = _values(
        conn,
        "tracks",
        stable_id=pk,
        stable_id_tier="inferred",
        title="Song (Original Mix)",
        artists_json=json.dumps(["Artist", "Guest"]),
        duration_ms=180_000,
        file_path="missing-audio.wav",
        created_at=_T0,
        updated_at=stamp,
        origin_device_id=_DEV_B,
        deleted_at=None,
    )
    values.update(overrides)
    return protocol.RowChange(table="tracks", pk=(pk,), values=values, hash_pending=pending)


def _seed(conn: sqlite3.Connection, pk: str = "stored", *, stamp: str = _T0, **overrides: object) -> None:
    change = _track(conn, pk, stamp=stamp, **overrides)
    columns = tuple(change.values)
    conn.execute(
        f"INSERT INTO tracks ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        tuple(change.values[column] for column in columns),
    )
    conn.commit()


@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("stamp", [_T0, _T1, _T2])
def test_hashless_match_collapses_without_hash_invention(tmp_path: Path, pending: bool, stamp: str) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn, stamp=_T1)
        outcome = engine.hub_apply(conn, [_track(conn, "incoming", stamp=stamp, pending=pending)])
        rows = conn.execute(
            "SELECT stable_id, content_hash, audio_hash FROM tracks WHERE deleted_at IS NULL"
        ).fetchall()
        assert len(rows) == 1
        assert rows[0][1:] == (None, None)
        assert outcome.identity_conflicts == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"title": " song (original mix) ", "artists_json": '["guest", "ARTIST"]'}, "incoming_wins"),
        ({"duration_ms": 181_000}, "incoming_wins"),
        ({"duration_ms": 179_000}, "incoming_wins"),
        ({"duration_ms": 181_001}, "none"),
        ({"duration_ms": None}, "none"),
        ({"duration_ms": 180_000.5}, "none"),
        ({"duration_ms": float("inf")}, "none"),
        ({"duration_ms": True}, "none"),
        ({"title": "Song (Remix)"}, "none"),
        ({"title": ""}, "none"),
        ({"artists_json": "[]"}, "none"),
        ({"artists_json": '[""]'}, "none"),
        ({"artists_json": "[1]"}, "none"),
        ({"artists_json": '{"artist": "Artist"}'}, "none"),
        ({"artists_json": "not json"}, "none"),
        ({"artists_json": '["Artist"]'}, "none"),
        ({"artists_json": '["Artist", "Guest", "Guest"]'}, "none"),
        ({"deleted_at": _T1}, "none"),
        ({"content_hash": "a" * 64}, "none"),
    ],
)
def test_metadata_validation_and_duration_boundary(tmp_path: Path, overrides: dict, expected: str) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn)
        decision = resolve_track_identity(conn, _track(conn, "incoming", **overrides))
        assert decision.kind == expected
    finally:
        conn.close()


def test_metadata_nfc_preserves_artist_multiplicity() -> None:
    left = metadata_identity({"title": "Cafe\u0301", "artists_json": '["A", "A"]', "duration_ms": 1})
    right = metadata_identity({"title": "Caf\u00e9", "artists_json": '["a", "a"]', "duration_ms": 1})
    assert left == right
    assert left is not None and left.key[1] == ("a", "a")


@pytest.mark.parametrize(
    "stored_overrides, incoming_overrides",
    [
        ({"isrc": "USRC17607839"}, {"isrc": "GBUM71800001", "pending": False}),
        ({}, {}),
    ],
)
def test_ambiguous_or_conflicting_metadata_is_held(
    tmp_path: Path,
    stored_overrides: dict,
    incoming_overrides: dict,
) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn, **stored_overrides)
        if not stored_overrides:
            _seed(conn, "other")
        outcome = engine.hub_apply(conn, [_track(conn, "incoming", **incoming_overrides)])
        assert outcome.identity_conflicts == 1
        assert conn.execute("SELECT 1 FROM tracks WHERE stable_id = 'incoming'").fetchone() is None
    finally:
        conn.close()


def test_tombstone_and_persisted_loser_are_not_metadata_candidates(tmp_path: Path) -> None:
    from apps.sync_hub.engine_identity_map import record_identity_remap

    conn = _open_hub(tmp_path)
    try:
        _seed(conn, "removed", deleted_at=_T1)
        _seed(conn, "loser")
        _seed(conn, "survivor", title="Different song")
        record_identity_remap(conn, {}, "loser", "survivor")
        assert resolve_track_identity(conn, _track(conn, "incoming")).kind == "none"
    finally:
        conn.close()


def test_metadata_index_scans_once_and_refreshes_batch_mutations(tmp_path: Path) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn)
        statements: list[str] = []
        index = MetadataCandidateIndex(conn)
        conn.set_trace_callback(statements.append)
        for _ in range(10):
            assert len(index.matches(_track(conn, "incoming").values, "incoming")) == 1
        scans = [sql for sql in statements if "FROM tracks WHERE deleted_at IS NULL" in sql]
        assert len(scans) == 1
        conn.execute("UPDATE tracks SET title = 'Different song' WHERE stable_id = 'stored'")
        index.refresh(["stored"])
        assert index.matches(_track(conn, "incoming").values, "incoming") == []
        conn.execute("DELETE FROM tracks WHERE stable_id = 'stored'")
        index.refresh(["stored"])
        assert index.matches(_track(conn, "incoming").values, "incoming") == []
    finally:
        conn.set_trace_callback(None)
        conn.close()


def test_same_batch_pending_matches_the_earlier_insert(tmp_path: Path) -> None:
    conn = _open_hub(tmp_path)
    try:
        result = engine.hub_apply(conn, [_track(conn, "first"), _track(conn, "second", stamp=_T2)])
        assert result.identity_conflicts == 0
        assert conn.execute("SELECT COUNT(*) FROM tracks WHERE deleted_at IS NULL").fetchone()[0] == 1
    finally:
        conn.close()


@pytest.mark.parametrize("split_batches", [False, True])
def test_metadata_conflict_holds_dependent_rows(tmp_path: Path, split_batches: bool) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn)
        _seed(conn, "other")
        child = protocol.RowChange(
            table="track_vendor_ids",
            pk=("incoming", "rekordbox"),
            values=_values(
                conn,
                "track_vendor_ids",
                stable_id="incoming",
                vendor="rekordbox",
                vendor_id="1",
                updated_at=_T1,
                origin_device_id=_DEV_B,
            ),
        )
        if split_batches:
            first = engine.hub_apply(conn, [_track(conn, "incoming")])
            assert first.identity_conflicts == 1
            conn.commit()
            conn.close()
            conn = _open_hub(tmp_path)
            outcome = engine.hub_apply(conn, [child])
            assert outcome.identity_conflicts == outcome.quarantined == 1
        else:
            outcome = engine.hub_apply(conn, [_track(conn, "incoming"), child])
            assert outcome.identity_conflicts == outcome.quarantined == 2
        assert conn.execute("SELECT COUNT(*) FROM track_vendor_ids").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_split_batch_hold_preserves_playlist_and_releases_on_parent_retry(tmp_path: Path) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn)
        _seed(conn, "other")
        playlist = protocol.RowChange(
            table="playlists",
            pk=("playlist",),
            values=_values(
                conn,
                "playlists",
                playlist_id="playlist",
                name="Original",
                vendor="webui",
                vendor_pl_id="playlist",
                created_at=_T0,
                updated_at=_T0,
                origin_device_id=_DEV_B,
                forbid_duplicates=0,
                kind="playlist",
            ),
            members=(),
        )
        assert engine.hub_apply(conn, [playlist]).accepted == 1
        assert engine.hub_apply(conn, [_track(conn, "incoming")]).identity_conflicts == 1
        conn.commit()
        conn.close()
        conn = _open_hub(tmp_path)
        replacement = protocol.RowChange(
            table="playlists",
            pk=playlist.pk,
            values={**playlist.values, "name": "Replacement", "updated_at": _T2},
            members=(_values(conn, "playlist_memberships", playlist_id="playlist", stable_id="incoming", position=0),),
        )
        held = engine.hub_apply(conn, [replacement])
        assert held.identity_conflicts == held.quarantined == 1
        assert conn.execute("SELECT name FROM playlists").fetchone() == ("Original",)
        # Reoffering corrected parent metadata must reevaluate, not hold itself forever.
        resolved = engine.hub_apply(conn, [_track(conn, "incoming", title="Different song")])
        assert resolved.accepted == 1
        conn.commit()
        conn.close()
        conn = _open_hub(tmp_path)
        assert engine.hub_apply(conn, [replacement]).accepted == 1
        assert conn.execute("SELECT stable_id FROM playlist_memberships").fetchall() == [("incoming",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


@pytest.mark.parametrize("same_hash", [False, True])
def test_multiple_metadata_candidates_must_share_one_strong_group(tmp_path: Path, same_hash: bool) -> None:
    conn = _open_hub(tmp_path)
    try:
        _seed(conn, content_hash="a" * 64)
        _seed(conn, "other", content_hash=("a" if same_hash else "b") * 64)
        result = engine.hub_apply(conn, [_track(conn, "incoming", stamp=_T2)])
        assert result.identity_conflicts == (0 if same_hash else 1)
        if same_hash:
            assert conn.execute("SELECT stable_id, content_hash FROM tracks").fetchall() == [("incoming", None)]
        else:
            assert conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0] == 2
    finally:
        conn.close()


def test_index_refresh_drops_newly_persisted_loser(tmp_path: Path) -> None:
    from apps.sync_hub.engine_identity_map import record_identity_remap

    conn = _open_hub(tmp_path)
    try:
        _seed(conn)
        index = MetadataCandidateIndex(conn)
        values = _track(conn, "incoming").values
        assert len(index.matches(values, "incoming")) == 1
        record_identity_remap(conn, {}, "stored", "survivor")
        index.refresh(["stored", "survivor"])
        assert index.matches(values, "incoming") == []
    finally:
        conn.close()
