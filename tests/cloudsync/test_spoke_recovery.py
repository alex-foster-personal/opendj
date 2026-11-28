"""CLOUDSYNC-07: a spoke recovers from the two identified causes of the Air brick.

Reproduces, on the real hub router and the real ``run_sync``, the two defects
that held the Air in ``SyncDigestMismatch`` on every sync (Sun 27 Sep 2026):

* a persisted ``sync_identity_remap`` loser the hub still counts as an
  independent, sync-eligible track, while the spoke never stores it and moves
  its children onto the remap survivor;
* a legacy NFD ``track_locations`` row next to its NFC twin, which the hub
  collapsed and the spoke kept (``test_spoke_twin_collapse.py``).

The negative control keeps the ADR 04 c6 alarm honest: a remap the hub does
not contradict is kept, and any other divergence still hard-stops.

[if] a proven brick cause survives a sync, or other divergence hides [then] fail, [else stop].
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import machine_identity
from apps.shared.state.ids import stable_id
from apps.sync_hub import client, engine, protocol
from apps.sync_hub.engine_identity_map import (
    load_identity_remap,
    prepare_spoke_identity,
    record_identity_remap,
)
from tests.cloudsync.test_hub_sync import (
    _DEV_A,
    _DEV_B,
    _T0,
    _T1,
    _T2,
    _insert_playlist,
    _log,
    _open,
    _set_members,
    _sync,
    _TestClientTransport,
)
from tests.cloudsync.test_track_identity_collapse import (
    _HASH_A,
    _insert_field,
    _insert_identified_track,
    _insert_vendor,
)

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

# Invented fixture ids. _LOSER is stable_id(isrc=_LOSER_ISRC); the others are
# sha1 digests of fixed labels, chosen to keep the original relative order.
_LOSER_ISRC = "XXFAK2600001"  # XX: ISO user-assigned code, no ISRC agency allocation
_SURVIVOR = "bae04d8aecda9c6aea08bb4e666226ff796950c5"
_LOSER = "6c7cc275e10f2f0da7882a079aad18f90c173f79"
_GHOST = "fc9ba13925fc8c71935cff6c86510f09e299e8b7"
_TERMINAL = "cc498f4bac0ba847c60e2a55816ec9b976fc8211"
_HASH_TERMINAL = "c" * 64
_PLAYLIST = "acdc22f11d5558686c2283336c9f70ab54dd7753"
_NFC_PATH = unicodedata.normalize("NFC", "/Users/dev/Music/Café del Mar.mp3")


# ----- helpers ---------------------------------------------------------------


def _fields(conn: sqlite3.Connection, stable_id: str) -> dict[str, str]:
    return {
        str(name): str(value)
        for name, value in conn.execute(
            "SELECT field_name, value_json FROM track_fields WHERE stable_id = ?",
            (stable_id,),
        )
    }


def _members(conn: sqlite3.Connection, playlist_id: str) -> list[str]:
    return [
        str(row[0])
        for row in conn.execute(
            "SELECT stable_id FROM playlist_memberships WHERE playlist_id = ? ORDER BY position",
            (playlist_id,),
        )
    ]


def _is_live(conn: sqlite3.Connection, stable_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM tracks WHERE stable_id = ? AND deleted_at IS NULL", (stable_id,)).fetchone()
    return row is not None


def _overall_digest(data_dir: Path) -> str:
    conn = _open(data_dir)
    try:
        return protocol.sync_digest(conn).overall
    finally:
        conn.close()


def _hub_seq(hub_dir: Path) -> int:
    conn = _open(hub_dir)
    try:
        return engine.current_seq(conn)
    finally:
        conn.close()


def _insert_machine_location(
    conn: sqlite3.Connection,
    *,
    location_id: str,
    stable_id: str,
    machine_id: str,
    file_path: str,
    updated_at: str,
    logged: bool,
) -> None:
    """A per-machine local location row.

    ``logged=False`` is a row whose changelog entry is already below the push
    fence: the incremental push will never select it again.
    """
    stamped = _log(conn, "track_locations", (location_id,), _DEV_A, updated_at) if logged else updated_at
    conn.execute(
        "INSERT INTO track_locations("
        "location_id, stable_id, machine_id, kind, role, file_path, available, "
        "created_at, updated_at, origin_device_id) "
        "VALUES (?, ?, ?, 'local', 'primary', ?, 1, ?, ?, ?)",
        (location_id, stable_id, machine_id, file_path, _T0, stamped, _DEV_A),
    )


def _seed_two_distinct_tracks_on_b(spoke_b: Path) -> None:
    """Survivor (content hash) and loser (ISRC only): no shared identity key."""
    conn = _open(spoke_b)
    try:
        _insert_identified_track(
            conn,
            _SURVIVOR,
            title="survivor",
            updated_at=_T0,
            origin=_DEV_B,
            content_hash=_HASH_A,
        )
        _insert_identified_track(
            conn,
            _LOSER,
            title="loser",
            updated_at=_T0,
            origin=_DEV_B,
            isrc=_LOSER_ISRC,
            tier="isrc",
        )
        for stable_id, bpm, key in ((_SURVIVOR, "128", '"8A"'), (_LOSER, "100", '"4A"')):
            _insert_field(conn, stable_id, field_name="bpm", value_json=bpm, updated_at=_T1, origin=_DEV_B)
            _insert_field(conn, stable_id, field_name="key", value_json=key, updated_at=_T1, origin=_DEV_B)
        _insert_vendor(conn, _SURVIVOR, vendor="rekordbox", vendor_id="111", updated_at=_T1, origin=_DEV_B)
        _insert_vendor(conn, _LOSER, vendor="rekordbox", vendor_id="222", updated_at=_T1, origin=_DEV_B)
        _insert_playlist(conn, _PLAYLIST, name="gig", updated_at=_T1, origin=_DEV_B)
        _set_members(conn, _PLAYLIST, (_SURVIVOR, _LOSER), updated_at=_T2, origin=_DEV_B)
        conn.commit()
    finally:
        conn.close()


def _seed_two_bare_tracks_on_b(spoke_b: Path) -> None:
    """Survivor and loser with no shared identity key and no children at all."""
    conn = _open(spoke_b)
    try:
        _insert_identified_track(
            conn,
            _SURVIVOR,
            title="survivor",
            updated_at=_T0,
            origin=_DEV_B,
            content_hash=_HASH_A,
        )
        _insert_identified_track(
            conn,
            _LOSER,
            title="loser",
            updated_at=_T0,
            origin=_DEV_B,
            isrc=_LOSER_ISRC,
            tier="isrc",
        )
        conn.commit()
    finally:
        conn.close()


def _local_vs_hub(data_dir: Path, hub_dir: Path) -> tuple[protocol.SyncDigest, protocol.SyncDigest]:
    digests = []
    for path in (data_dir, hub_dir):
        conn = _open(path)
        try:
            digests.append(protocol.sync_digest(conn))
        finally:
            conn.close()
    return digests[0], digests[1]


class _WritesOnceBefore:
    """A hub link that runs ``write`` once, just before the first GET to ``suffix``.

    Stands in for a user edit landing mid-sync at an exact protocol step.
    ``when`` narrows the step to a GET whose query parameters it accepts.
    """

    def __init__(
        self,
        inner: _TestClientTransport,
        suffix: str,
        write: Any,
        when: Callable[[Mapping[str, str | Sequence[str]]], bool] | None = None,
    ) -> None:
        self._inner = inner
        self._suffix = suffix
        self._write = write
        self._when = when
        self.fired = False

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._inner.post(path, payload)

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        wanted = self._when is None or self._when(params)
        if not self.fired and wanted and path.endswith(self._suffix):
            self.fired = True
            self._write()
        return self._inner.get(path, params)


def _a_stale_remap_holding_a_pushed_loser_location(hub: _TestClientTransport, spoke_a: Path, spoke_b: Path) -> None:
    """The loser's location already on the hub, then moved onto the survivor.

    Its changelog entry is below the push fence, so round one offers nothing
    the guard could see; only an edit made during the sync puts it back in
    an offer, keyed to the survivor.
    """
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        _insert_machine_location(
            conn,
            location_id="loc-loser",
            stable_id=_LOSER,
            machine_id=machine_identity.get_or_create_machine_id(spoke_a),
            file_path=_NFC_PATH,
            updated_at=_T1,
            logged=True,
        )
        conn.commit()
    finally:
        conn.close()
    _sync(spoke_a, hub, "spoke-a")
    _leave_a_stale_remap_on(spoke_a)


def _edit_the_moved_location(spoke_a: Path) -> None:
    conn = _open(spoke_a)
    try:
        stamp = _log(conn, "track_locations", ("loc-loser",), _DEV_A, _T2)
        conn.execute(
            "UPDATE track_locations SET available = 0, updated_at = ? WHERE location_id = 'loc-loser'",
            (stamp,),
        )
        conn.commit()
    finally:
        conn.close()


def _hub_location_owner(hub_dir: Path) -> str:
    conn = _open(hub_dir)
    try:
        row = conn.execute("SELECT stable_id FROM track_locations WHERE location_id = 'loc-loser'").fetchone()
        return str(row[0])
    finally:
        conn.close()


def _leave_a_stale_remap_on(spoke_a: Path) -> None:
    """The Air's history: a remap the hub no longer holds, loser never stored.

    The children move through the real ``prepare_spoke_identity`` path, which
    keeps each moved row's stamp; only the loser's own ``tracks`` row is
    removed by hand, because the Air never stored it at all.
    """
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        prepare_spoke_identity(conn)
        conn.execute("DELETE FROM tracks WHERE stable_id = ?", (_LOSER,))
        conn.commit()
    finally:
        conn.close()


# ----- stale identity remap ---------------------------------------------------


def test_the_loser_fixture_id_is_the_real_isrc_derived_stable_id() -> None:
    """If _LOSER drifts from stable_id(isrc=_LOSER_ISRC) the ISRC-tier loser is fiction."""
    assert stable_id(isrc=_LOSER_ISRC) == (_LOSER, "isrc")


def test_a_stale_identity_remap_heals_in_one_sync_without_touching_the_hub(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a remap the hub contradicts bricks the spoke or leaks onto the hub then broken"""
    print("if a remap the hub contradicts bricks the spoke or leaks onto the hub then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    _leave_a_stale_remap_on(spoke_a)

    assert _overall_digest(spoke_a) != _overall_digest(hub_dir), (
        "control: the fixture must reproduce the Air's divergence, or the heal proves nothing"
    )
    hub_seq_before = _hub_seq(hub_dir)

    result = _sync(spoke_a, hub, "spoke-a")

    assert result.stale_identity_remaps_dropped == 1, "the recovery never ran"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    assert _hub_seq(hub_dir) == hub_seq_before, "the recovery pushed rows onto the hub"
    conn = _open(spoke_a)
    try:
        assert _LOSER not in load_identity_remap(conn)
        assert _is_live(conn, _LOSER), "the hub's live track never reached the spoke"
        assert _fields(conn, _LOSER) == {"bpm": "100", "key": '"4A"'}
        assert _fields(conn, _SURVIVOR) == {"bpm": "128", "key": '"8A"'}
        assert _members(conn, _PLAYLIST) == [_SURVIVOR, _LOSER]
    finally:
        conn.close()
    hub_conn = _open(hub_dir)
    try:
        assert _fields(hub_conn, _SURVIVOR) == {"bpm": "128", "key": '"8A"'}
    finally:
        hub_conn.close()

    again = _sync(spoke_a, hub, "spoke-a")
    assert again.stale_identity_remaps_dropped == 0
    assert again.rounds == 1, "a healed spoke must sync in one ordinary round"


def test_a_remap_the_hub_does_not_contradict_is_kept_and_divergence_still_raises(
    hub: _TestClientTransport, spoke_a: Path, spoke_b: Path
) -> None:
    """if the recovery drops a remap without hub evidence or hides a real divergence then broken"""
    print("if the recovery drops a remap without hub evidence or hides a real divergence then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _GHOST, _SURVIVOR)
        # Exactly the bug the digest exists for: content changed, stamp not.
        conn.execute(
            "UPDATE tracks SET title = ? WHERE stable_id = ?",
            ("silently rewritten", _SURVIVOR),
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(client.SyncDigestMismatch, match="tracks"):
        _sync(spoke_a, hub, "spoke-a")

    conn = _open(spoke_a)
    try:
        assert load_identity_remap(conn).get(_GHOST) == _SURVIVOR, (
            "a remap whose loser the hub does not serve was dropped"
        )
    finally:
        conn.close()


def test_a_stale_remap_behind_an_inconclusive_tracks_digest_is_recovered(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a stored remap loser with no children leaves the spoke inconclusive forever then broken

    The loser is still stored here, so it is held out of the local digest and
    counted as quarantined while the hub hashes it: ``tracks`` differs, is
    the only table that does, and the settle accepts it as unmeasured.
    """
    print("if a stored remap loser with no children leaves the spoke inconclusive forever then broken")
    _seed_two_bare_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        assert _is_live(conn, _LOSER), "control: the loser must still be stored here"
    finally:
        conn.close()
    local, remote = _local_vs_hub(spoke_a, hub_dir)
    assert local.divergent_tables(remote) == ("tracks",), "control: only tracks may differ"
    assert local.inconclusive_tables(remote) == ("tracks",), (
        "control: the difference must read as inconclusive, the shape that skipped recovery"
    )

    result = _sync(spoke_a, hub, "spoke-a")

    assert result.stale_identity_remaps_dropped == 1, "the inconclusive settle skipped recovery"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    conn = _open(spoke_a)
    try:
        assert _LOSER not in load_identity_remap(conn)
    finally:
        conn.close()


def test_a_push_that_would_spread_a_stale_remap_is_refused_before_it_leaves(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a stale remap's moved rows reach the hub before recovery runs then broken

    A location this spoke recorded for the loser and has not pushed yet is
    moved onto the survivor by the remap, keeping its pending changelog
    entry. Pushing it would re-key the loser's data on the hub, where no
    retirement can take it back, so the sync must halt first.
    """
    print("if a stale remap's moved rows reach the hub before recovery runs then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        _insert_machine_location(
            conn,
            location_id="loc-loser",
            stable_id=_LOSER,
            machine_id=machine_identity.get_or_create_machine_id(spoke_a),
            file_path=_NFC_PATH,
            updated_at=_T2,
            logged=True,
        )
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        prepare_spoke_identity(conn)
        moved = conn.execute("SELECT stable_id FROM track_locations WHERE location_id = 'loc-loser'").fetchone()
        assert moved == (_SURVIVOR,), "control: the remap must have moved the pending row"
    finally:
        conn.close()
    hub_seq_before = _hub_seq(hub_dir)

    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        _sync(spoke_a, hub, "spoke-a")

    assert _hub_seq(hub_dir) == hub_seq_before, "the moved row reached the hub"
    conn = _open(spoke_a)
    try:
        assert load_identity_remap(conn).get(_LOSER) == _SURVIVOR, (
            "a remap was dropped without a human deciding the moved rows"
        )
    finally:
        conn.close()


def test_a_stale_remap_at_the_head_of_a_chain_still_guards_the_push(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a chain's stale head lets its moved row reach the hub under the terminal then broken

    ``loser -> survivor -> terminal`` moves the loser's pending location to
    the terminal, a track only this spoke holds so far, while the pair the
    hub contradicts names the survivor.
    """
    print("if a chain's stale head lets its moved row reach the hub under the terminal then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        _insert_identified_track(
            conn,
            _TERMINAL,
            title="terminal",
            updated_at=_T2,
            origin=_DEV_A,
            content_hash=_HASH_TERMINAL,
        )
        _insert_machine_location(
            conn,
            location_id="loc-loser",
            stable_id=_LOSER,
            machine_id=machine_identity.get_or_create_machine_id(spoke_a),
            file_path=_NFC_PATH,
            updated_at=_T2,
            logged=True,
        )
        remap: dict[str, str] = {}
        record_identity_remap(conn, remap, _LOSER, _SURVIVOR)
        record_identity_remap(conn, remap, _SURVIVOR, _TERMINAL)
        conn.commit()
        prepare_spoke_identity(conn)
        moved = conn.execute("SELECT stable_id FROM track_locations WHERE location_id = 'loc-loser'").fetchone()
        assert moved == (_TERMINAL,), f"control: the chain must move the row to its end: {moved}"
    finally:
        conn.close()
    hub_seq_before = _hub_seq(hub_dir)

    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        _sync(spoke_a, hub, "spoke-a")

    assert _hub_seq(hub_dir) == hub_seq_before, "the moved row reached the hub"


def test_a_chain_whose_ends_the_hub_serves_apart_still_guards_the_push(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a chain whose ends the hub serves apart lets its moved row out then broken

    ``loser -> ghost -> survivor`` with the ghost absent from the hub: no
    immediate pair has both halves live, yet the chain moves the loser's
    pending location to the survivor, a track the hub serves apart from the
    loser. The pair is stale against its terminal.
    """
    print("if a chain whose ends the hub serves apart lets its moved row out then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        _insert_machine_location(
            conn,
            location_id="loc-loser",
            stable_id=_LOSER,
            machine_id=machine_identity.get_or_create_machine_id(spoke_a),
            file_path=_NFC_PATH,
            updated_at=_T2,
            logged=True,
        )
        remap: dict[str, str] = {}
        record_identity_remap(conn, remap, _LOSER, _GHOST)
        record_identity_remap(conn, remap, _GHOST, _SURVIVOR)
        conn.commit()
        prepare_spoke_identity(conn)
        moved = conn.execute("SELECT stable_id FROM track_locations WHERE location_id = 'loc-loser'").fetchone()
        assert moved == (_SURVIVOR,), f"control: the chain must move the row to its end: {moved}"
    finally:
        conn.close()
    hub_seq_before = _hub_seq(hub_dir)

    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        _sync(spoke_a, hub, "spoke-a")

    assert _hub_seq(hub_dir) == hub_seq_before, "the moved row reached the hub"


def test_a_moved_row_edited_mid_sync_is_refused_on_the_settle_round(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a settle round pushes a stale remap's moved row unchecked then broken"""
    print("if a settle round pushes a stale remap's moved row unchecked then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    assert _hub_location_owner(hub_dir) == _LOSER, "control: the hub holds it under the loser"
    edit = _WritesOnceBefore(hub, "/digest", lambda: _edit_the_moved_location(spoke_a))

    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the mid-sync edit never happened"
    assert _hub_location_owner(hub_dir) == _LOSER, "the moved row was re-keyed on the hub"
