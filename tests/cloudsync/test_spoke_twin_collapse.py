"""CLOUDSYNC-07: NFC location twins collapse before every offer.

The Air held legacy NFD ``track_locations`` rows beside their NFC twins; the
hub collapsed each pair on arrival and the spoke kept both, so its
``track_locations`` digest never matched again (Sun 27 Sep 2026). Split from
``test_spoke_recovery.py``, which covers the stale identity remap cause.

[if] a twin survives, a newer edit is lost, or a lone rewrite counts [then] fail, [else stop].
"""

from __future__ import annotations

import logging
import sqlite3
import unicodedata
from pathlib import Path

import pytest

from apps.shared.state import machine_identity, normalize_locations
from apps.sync_hub import client_recovery
from tests.cloudsync.test_hub_sync import (
    _DEV_A,
    _T0,
    _T1,
    _T2,
    _open,
    _sync,
    _TestClientTransport,
)
from tests.cloudsync.test_spoke_recovery import (
    _NFC_PATH,
    _insert_machine_location,
    _overall_digest,
)
from tests.cloudsync.test_track_identity_collapse import _HASH_A, _insert_identified_track

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

_TRACK = "2746fefde8118e4a5359aac416ee626c97f83d64"
_NFD_PATH = unicodedata.normalize("NFD", _NFC_PATH)


# ----- helpers ---------------------------------------------------------------


def _registered_machine_id(conn: sqlite3.Connection, data_dir: Path) -> str:
    """This spoke's ``machines`` row, which ``track_locations.machine_id`` references."""
    return machine_identity.register_machine(conn, data_dir=data_dir, name=data_dir.name).machine_id


def _location_paths(conn: sqlite3.Connection) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT file_path FROM track_locations WHERE stable_id = ? ORDER BY location_id",
            (_TRACK,),
        )
    ]


# ----- NFC location twins -----------------------------------------------------


def test_an_nfd_location_twin_collapses_before_the_offer(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path
) -> None:
    """if a legacy NFD location next to its NFC twin bricks the spoke then broken

    The Air's end state, built directly: the hub holds only the NFC row (it
    collapsed the NFD one long ago), the spoke still holds both, and the NFD
    row's changelog entry is already below the push fence.
    """
    print("if a legacy NFD location next to its NFC twin bricks the spoke then broken")
    conn = _open(spoke_a)
    try:
        _insert_identified_track(
            conn,
            _TRACK,
            title="twin",
            updated_at=_T0,
            origin=_DEV_A,
            content_hash=_HASH_A,
        )
        conn.commit()
    finally:
        conn.close()
    _sync(spoke_a, hub, "spoke-a")
    machine_id = machine_identity.get_or_create_machine_id(spoke_a)

    conn = _open(spoke_a)
    try:
        _insert_machine_location(
            conn,
            location_id="loc-nfc",
            stable_id=_TRACK,
            machine_id=machine_id,
            file_path=_NFC_PATH,
            updated_at=_T1,
            logged=True,
        )
        conn.commit()
    finally:
        conn.close()
    _sync(spoke_a, hub, "spoke-a")

    conn = _open(spoke_a)
    try:
        _insert_machine_location(
            conn,
            location_id="loc-nfd",
            stable_id=_TRACK,
            machine_id=machine_id,
            file_path=_NFD_PATH,
            updated_at=_T0,
            logged=False,
        )
        conn.commit()
        assert len(_location_paths(conn)) == 2, "control: the twin must exist before the sync"
    finally:
        conn.close()
    assert _overall_digest(spoke_a) != _overall_digest(hub_dir), (
        "control: the fixture must reproduce the Air's divergence, or the collapse proves nothing"
    )

    result = _sync(spoke_a, hub, "spoke-a")

    assert result.location_twins_repaired == 1, "the collapse never ran"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    for data_dir in (spoke_a, hub_dir):
        conn = _open(data_dir)
        try:
            assert _location_paths(conn) == [_NFC_PATH], data_dir.name
        finally:
            conn.close()


def test_a_newer_edit_landing_after_the_precheck_survives_the_collapse(
    spoke_a: Path,
) -> None:
    """if the collapse deletes a twin edited after the unlocked scan then broken

    The unlocked scan plans NFC over NFD; another writer then gives the NFD
    row a newer stamp before the write lock is taken. The winner must be
    elected again under the lock, so the newer edit is the one kept. SQLite's
    own statement trace on the collapsing connection lands that edit at the
    exact moment ``BEGIN IMMEDIATE`` starts, before it takes the lock.
    """
    print("if the collapse deletes a twin edited after the unlocked scan then broken")
    conn = _open(spoke_a)
    try:
        machine_id = _registered_machine_id(conn, spoke_a)
        _insert_identified_track(
            conn,
            _TRACK,
            title="twin",
            updated_at=_T0,
            origin=_DEV_A,
            content_hash=_HASH_A,
        )
        _insert_machine_location(
            conn,
            location_id="loc-nfc",
            stable_id=_TRACK,
            machine_id=machine_id,
            file_path=_NFC_PATH,
            updated_at=_T1,
            logged=True,
        )
        _insert_machine_location(
            conn,
            location_id="loc-nfd",
            stable_id=_TRACK,
            machine_id=machine_id,
            file_path=_NFD_PATH,
            updated_at=_T0,
            logged=True,
        )
        conn.commit()
        planned_before = [c.winner.location_id for c in normalize_locations.scan(conn)]
    finally:
        conn.close()
    statements: list[str] = []

    def edit_as_the_lock_is_requested(statement: str) -> None:
        statements.append(statement)
        if statement.startswith("BEGIN IMMEDIATE") and statements.count(statement) == 1:
            writer = _open(spoke_a)
            try:
                writer.execute(
                    "UPDATE track_locations SET updated_at = ? WHERE location_id = 'loc-nfd'",
                    (_T2,),
                )
                writer.commit()
            finally:
                writer.close()

    conn = _open(spoke_a)
    try:
        conn.set_trace_callback(edit_as_the_lock_is_requested)
        repaired = client_recovery.collapse_location_twins(conn)
        conn.set_trace_callback(None)
        rows = conn.execute("SELECT location_id, file_path, updated_at FROM track_locations").fetchall()
    finally:
        conn.close()

    lock_at = next(i for i, sql in enumerate(statements) if sql.startswith("BEGIN IMMEDIATE"))
    assert planned_before == ["loc-nfc"], "control: the unlocked plan must pick the NFC twin"
    assert any("track_locations" in sql for sql in statements[:lock_at]), (
        "control: the unlocked scan must run before the lock is requested"
    )
    assert repaired == 1
    assert rows == [("loc-nfd", _NFC_PATH, _T2)], "the newer edit was deleted"


def test_a_lone_nfd_location_is_rewritten_but_not_counted_as_a_twin(
    spoke_a: Path,
) -> None:
    """if a lone path rewrite is reported as a collapsed twin then broken"""
    print("if a lone path rewrite is reported as a collapsed twin then broken")
    conn = _open(spoke_a)
    try:
        machine_id = _registered_machine_id(conn, spoke_a)
        _insert_identified_track(
            conn,
            _TRACK,
            title="lone",
            updated_at=_T0,
            origin=_DEV_A,
            content_hash=_HASH_A,
        )
        _insert_machine_location(
            conn,
            location_id="loc-nfd",
            stable_id=_TRACK,
            machine_id=machine_id,
            file_path=_NFD_PATH,
            updated_at=_T0,
            logged=True,
        )
        conn.commit()
        repaired = client_recovery.collapse_location_twins(conn)
        assert _location_paths(conn) == [_NFC_PATH], "the lone NFD path was not rewritten"
    finally:
        conn.close()

    assert repaired == 0


def test_a_collision_chain_is_reported_at_error_before_the_offer(
    spoke_a: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """if the pre-offer pass leaves a collision chain without an ERROR naming it then broken

    ``newest`` shares a path with ``middle``, which shares a URL with
    ``oldest``. The survivors depend on the order the hub received them, so
    the pass touches none of the three, and the brick it leaves must say so.
    """
    print("if the pre-offer pass leaves a collision chain without an ERROR naming it then broken")
    conn = _open(spoke_a)
    try:
        machine_id = _registered_machine_id(conn, spoke_a)
        _insert_identified_track(
            conn,
            _TRACK,
            title="chain",
            updated_at=_T0,
            origin=_DEV_A,
            content_hash=_HASH_A,
        )
        nfd_url = unicodedata.normalize("NFD", "https://b.example/café.mp3")
        for location_id, path, url, stamp in (
            ("newest", _NFC_PATH, "https://a.example/x.mp3", _T2),
            ("middle", _NFD_PATH, nfd_url, _T1),
            ("oldest", "/music/other.mp3", unicodedata.normalize("NFC", nfd_url), _T0),
        ):
            conn.execute(
                "INSERT INTO track_locations(location_id, stable_id, machine_id, kind, role, "
                "file_path, remote_url, available, created_at, updated_at, origin_device_id) "
                "VALUES (?, ?, ?, 'local', 'primary', ?, ?, 1, ?, ?, ?)",
                (location_id, _TRACK, machine_id, path, url, _T0, stamp, _DEV_A),
            )
        conn.commit()
        with caplog.at_level(logging.ERROR, logger=client_recovery.__name__):
            repaired = client_recovery.collapse_location_twins(conn)
        kept = conn.execute("SELECT COUNT(*) FROM track_locations").fetchone()[0]
    finally:
        conn.close()

    assert repaired == 0
    assert kept == 3, "a chain row was deleted"
    reported = [record.getMessage() for record in caplog.records]
    assert any("collision chain" in line and "middle" in line for line in reported), reported
