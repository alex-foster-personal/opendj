"""Renaming a registered machine onto another machine id's name is refused, clearly.

Seen live on silver, Tue 3 Nov 2026 03:57Z: ``GET /api/v1/cloudsync/machines``
answered 500 "Internal Server Error". This machine's row ("silver") was being
renamed to the configured "silver-preview", a name a stale row under another
machine id already held. The upsert's UPDATE violated UNIQUE(machines.name),
the second ``ON CONFLICT`` clause does not cover an UPDATE-time violation, and
a raw ``sqlite3.IntegrityError`` escaped.

Regression one-liners:
  - [if] renaming a registered id onto another id's name raises anything but MachineNameConflictError [then] broken, [else stop]
  - [if] the refused rename changes any machines row [then] broken, [else stop]
  - [if] the error does not name both ids, the name, the holder's last_seen and how to resolve it [then] broken, [else stop]
  - [if] a NEW id whose name is taken stops adopting the existing row [then] broken, [else stop]
  - [if] name adoption leaves file or local writers on the minted id [then] broken, [else stop]
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.shared.state import locations, sync_stamp
from apps.shared.state import machine_identity as mid

pytestmark = pytest.mark.requirement("CLOUDSYNC-8314")

STALE_ID: str = "a" * 32
STALE_NAME: str = "silver-preview"
STALE_LAST_SEEN: str = "2026-10-20T09:00:00.000000+00:00"
_TS: str = "2026-11-03T03:57:00.000000+00:00"


def _insert_stale_row(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO machines(machine_id, name, platform, is_hub, data_root, "
        "first_seen, last_seen) VALUES (?, ?, 'macos', 0, '/old/preview', ?, ?)",
        (STALE_ID, STALE_NAME, STALE_LAST_SEEN, STALE_LAST_SEEN),
    )
    conn.commit()


def _all_rows(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
    return conn.execute("SELECT * FROM machines ORDER BY machine_id").fetchall()


def test_rename_onto_another_ids_name_is_refused_and_writes_nothing(
    state_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """if a rename onto a taken name raises IntegrityError or changes a row then broken"""
    data_dir = tmp_path / "live"
    own = mid.register_machine(state_conn, data_dir=data_dir, name="silver", now=_TS)
    _insert_stale_row(state_conn)
    before = _all_rows(state_conn)

    with pytest.raises(mid.MachineNameConflictError) as caught:
        mid.register_machine(state_conn, data_dir=data_dir, name=STALE_NAME, now=_TS)

    assert _all_rows(state_conn) == before
    message = str(caught.value)
    for fragment in (
        own.machine_id,
        STALE_ID,
        STALE_NAME,
        STALE_LAST_SEEN,
        "'silver'",
        "cloudsync-config.json",
        "Settings > CloudSync",
        "nothing was changed",
    ):
        assert fragment in message, (fragment, message)


def test_conflict_is_a_machine_identity_error(state_conn: sqlite3.Connection, tmp_path: Path) -> None:
    """if callers that catch MachineIdentityError miss the conflict then broken"""
    data_dir = tmp_path / "live"
    mid.register_machine(state_conn, data_dir=data_dir, name="silver", now=_TS)
    _insert_stale_row(state_conn)
    with pytest.raises(mid.MachineIdentityError):
        mid.register_machine(state_conn, data_dir=data_dir, name=STALE_NAME, now=_TS)


def test_new_id_with_a_taken_name_still_adopts_the_existing_row(state_conn: sqlite3.Connection, tmp_path: Path) -> None:
    """if a restored data dir (no row for its id yet) stops adopting the named row then broken"""
    _insert_stale_row(state_conn)
    adopted = mid.register_machine(state_conn, data_dir=tmp_path / "restored", name=STALE_NAME, now=_TS)
    assert adopted.machine_id == STALE_ID
    assert state_conn.execute("SELECT COUNT(*) FROM machines").fetchone()[0] == 1
    assert state_conn.execute("SELECT last_seen FROM machines WHERE machine_id = ?", (STALE_ID,)).fetchone()[0] == _TS
    assert mid.get_or_create_machine_id(tmp_path / "restored") == STALE_ID


def test_insert_path_adoption_keeps_local_writers_on_the_adopted_id(
    state_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """if name adoption leaves file or local writers on the minted id then broken"""
    sync_stamp.reset_machine_id_cache()
    try:
        _insert_stale_row(state_conn)
        adopted = mid.register_machine(state_conn, data_dir=tmp_path, name=STALE_NAME, now=_TS)

        assert adopted.machine_id == STALE_ID
        assert mid.machine_id_path(tmp_path).read_text(encoding="utf-8").strip() == STALE_ID
        assert sync_stamp.local_machine_id(state_conn) == STALE_ID
        assert sync_stamp.ensure_local_machine(state_conn) == STALE_ID

        stable_id = "b" * 40
        state_conn.execute(
            "INSERT INTO tracks(stable_id, stable_id_tier, created_at, updated_at) VALUES (?, 'inferred', ?, ?)",
            (stable_id, _TS, _TS),
        )
        audio = tmp_path / "adopted.aiff"
        audio.write_bytes(b"audio")
        locations.upsert_location(
            state_conn,
            stable_id=stable_id,
            kind="local",
            file_path=str(audio),
            now=_TS,
        )
        owner = state_conn.execute(
            "SELECT machine_id FROM track_locations WHERE stable_id = ?", (stable_id,)
        ).fetchone()
        assert owner == (STALE_ID,)
    finally:
        sync_stamp.reset_machine_id_cache()


def test_ensure_local_machine_adopts_when_default_name_is_taken(
    state_conn: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """if ensure_local_machine returns the pre-adoption id then broken"""
    monkeypatch.setattr(mid, "default_machine_name", lambda: STALE_NAME)
    _insert_stale_row(state_conn)
    sync_stamp.reset_machine_id_cache()
    try:
        assert sync_stamp.ensure_local_machine(state_conn) == STALE_ID
        assert mid.machine_id_path(tmp_path).read_text(encoding="utf-8").strip() == STALE_ID
    finally:
        sync_stamp.reset_machine_id_cache()


def test_rename_to_a_free_name_still_works(state_conn: sqlite3.Connection, tmp_path: Path) -> None:
    """if renaming onto an unused name is refused then broken"""
    data_dir = tmp_path / "live"
    mid.register_machine(state_conn, data_dir=data_dir, name="silver", now=_TS)
    _insert_stale_row(state_conn)
    renamed = mid.register_machine(state_conn, data_dir=data_dir, name="silver-2", now=_TS)
    assert renamed.name == "silver-2"


def test_openapi_lists_409_for_cloudsync_list_machines(tmp_path: Path) -> None:
    """[if] the served OpenAPI document omits the machines route's 409
    [then] generated clients cannot branch on it, [else stop]."""
    from apps.engine_core.app import create_app
    from apps.engine_core.config import EngineConfig

    spec = create_app(EngineConfig(data_dir=tmp_path)).openapi()
    responses = spec["paths"]["/api/v1/cloudsync/machines"]["get"]["responses"]
    assert "409" in responses, sorted(responses)
