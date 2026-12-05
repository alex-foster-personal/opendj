"""Local files survive identity collapse and repeated pulls (#16984).

[if] a collapse has usable local bytes [then] its primary path stays usable, [else stop].
"""

import json
from pathlib import Path

import pytest

from apps.shared.state import locations, sync_stamp
from apps.sync_hub import engine
from apps.sync_hub.engine_apply import finalize_identity_repairs
from apps.sync_hub.engine_identity_map import record_identity_remap
from tests.cloudsync.test_track_identity_collapse import (
    _DEV_A,
    _HASH_A,
    _T0,
    _T1,
    _incoming_track,
    _insert_identified_track,
    _open_hub,
)

pytestmark = pytest.mark.requirement("STATE-12")


@pytest.mark.parametrize("apply_name", ["hub_apply", "spoke_apply"])
def test_incoming_winner_keeps_legacy_local_path(tmp_path: Path, apply_name: str) -> None:
    local = tmp_path / "local.mp3"
    local.write_bytes(b"local audio")
    conn = _open_hub(tmp_path)
    try:
        _insert_identified_track(
            conn,
            "local",
            title="song",
            content_hash=_HASH_A,
            file_path=str(local),
            updated_at=_T0,
            origin=_DEV_A,
        )
        conn.commit()
        incoming = _incoming_track(
            conn,
            "remote",
            title="song",
            content_hash=_HASH_A,
            file_path=str(tmp_path / "absent.mp3"),
            updated_at=_T1,
        )
        apply = getattr(engine, apply_name)
        result = apply(conn, [incoming])
        assert result.quarantined == 0
        assert conn.execute("SELECT file_path FROM tracks WHERE stable_id='remote'").fetchone() == (str(local),)
        assert locations.local_audio_path(conn, "remote") == local
        assert conn.execute(
            "SELECT file_path FROM track_locations WHERE stable_id='remote' AND machine_id=? AND deleted_at IS NULL",
            (sync_stamp.local_machine_id(conn),),
        ).fetchone() == (str(local),)
        # A normal same-PK pull must not restore the remote hint.
        engine.spoke_apply(conn, [incoming])
        assert conn.execute("SELECT file_path FROM tracks WHERE stable_id='remote'").fetchone() == (str(local),)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_primary_local_location_beats_missing_paths(tmp_path: Path) -> None:
    local = tmp_path / "relinked.mp3"
    local.write_bytes(b"local audio")
    conn = _open_hub(tmp_path)
    try:
        _insert_identified_track(
            conn,
            "local",
            title="song",
            content_hash=_HASH_A,
            file_path=str(tmp_path / "gone.mp3"),
            updated_at=_T0,
            origin=_DEV_A,
        )
        locations.upsert_location(conn, stable_id="local", kind="local", file_path=str(local), role="primary")
        conn.commit()
        engine.hub_apply(
            conn,
            [
                _incoming_track(
                    conn,
                    "remote",
                    title="song",
                    content_hash=_HASH_A,
                    file_path=str(tmp_path / "remote.mp3"),
                    updated_at=_T1,
                )
            ],
        )
        assert conn.execute("SELECT file_path FROM tracks WHERE stable_id='remote'").fetchone() == (str(local),)
    finally:
        conn.close()


def test_same_pk_projection_does_not_stamp_track(tmp_path: Path) -> None:
    local = tmp_path / "local.mp3"
    local.write_bytes(b"local audio")
    conn = _open_hub(tmp_path)
    try:
        _insert_identified_track(
            conn,
            "same",
            title="song",
            file_path=str(local),
            updated_at=_T0,
            origin=_DEV_A,
        )
        conn.commit()
        incoming = _incoming_track(
            conn,
            "same",
            title="new title",
            file_path=str(tmp_path / "remote.mp3"),
            updated_at=_T1,
        )
        engine.spoke_apply(conn, [incoming])
        row = conn.execute("SELECT file_path, title, updated_at FROM tracks WHERE stable_id='same'").fetchone()
        assert row == (str(local), "new title", _T1)
    finally:
        conn.close()


@pytest.mark.parametrize(
    "kind,removed,directory", [("remote", False, False), ("local", True, False), ("local", False, True)]
)
def test_unusable_locations_do_not_supply_primary_path(
    tmp_path: Path, kind: str, removed: bool, directory: bool
) -> None:
    path = tmp_path / "unusable.mp3"
    if directory:
        path.mkdir()
    else:
        path.write_bytes(b"bytes")
    conn = _open_hub(tmp_path)
    try:
        _insert_identified_track(conn, "local", title="song", content_hash=_HASH_A, updated_at=_T0, origin=_DEV_A)
        location = locations.upsert_location(conn, stable_id="local", kind=kind, file_path=str(path))
        if removed:
            conn.execute("UPDATE track_locations SET deleted_at=? WHERE location_id=?", (_T1, location))
        conn.commit()
        hint = str(tmp_path / "absent.mp3")
        engine.hub_apply(
            conn, [_incoming_track(conn, "remote", title="song", content_hash=_HASH_A, file_path=hint, updated_at=_T1)]
        )
        assert conn.execute("SELECT file_path FROM tracks WHERE stable_id='remote'").fetchone() == (hint,)
    finally:
        conn.close()


def test_path_projection_uses_connection_data_dir_map(tmp_path: Path) -> None:
    local = tmp_path / "mapped.mp3"
    local.write_bytes(b"bytes")
    conn = _open_hub(tmp_path)
    try:
        data_dir = sync_stamp.data_dir_for_connection(conn)
        (data_dir / "path-map.json").write_text(
            json.dumps({"entries": [{"from": "Z:/foreign/song.mp3", "to": str(local)}]}),
            encoding="utf-8",
        )
        _insert_identified_track(
            conn,
            "local",
            title="song",
            content_hash=_HASH_A,
            file_path="Z:/foreign/song.mp3",
            updated_at=_T0,
            origin=_DEV_A,
        )
        conn.commit()
        engine.hub_apply(conn, [_incoming_track(conn, "remote", title="song", content_hash=_HASH_A, updated_at=_T1)])
        assert conn.execute("SELECT file_path FROM tracks WHERE stable_id='remote'").fetchone() == (str(local),)
    finally:
        conn.close()


def test_final_repair_retains_legacy_bytes_on_terminal_survivor(tmp_path: Path) -> None:
    local = tmp_path / "legacy.mp3"
    local.write_bytes(b"bytes")
    conn = _open_hub(tmp_path)
    try:
        _insert_identified_track(conn, "loser", title="song", file_path=str(local), updated_at=_T0, origin=_DEV_A)
        _insert_identified_track(conn, "winner", title="song", updated_at=_T1, origin=_DEV_A)
        record_identity_remap(conn, {}, "loser", "intermediate")
        record_identity_remap(conn, {}, "intermediate", "winner")
        finalize_identity_repairs(conn, ("loser",))
        assert conn.execute("SELECT stable_id, file_path FROM tracks").fetchall() == [("winner", str(local))]
        rows = conn.execute("SELECT location_id, stable_id FROM track_locations").fetchall()
        assert len(rows) == 1 and rows[0][1] == "winner"
        assert conn.execute("SELECT row_pk FROM local_changelog WHERE table_name='track_locations'").fetchall() == [
            (json.dumps([rows[0][0]], separators=(",", ":")),)
        ]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()
