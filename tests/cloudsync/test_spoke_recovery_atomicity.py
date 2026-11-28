"""CLOUDSYNC-07: a stale remap is retired only together with its rows' repair.

The remap is the only thing that marks a moved row as the loser's, so no
committed state may ever hold the remap gone while a row it moved still
stands keyed to the survivor: a process that died there would push that row
next sync, unguarded. Retirement is one write-locked transaction, after
every hub read, that first proves nothing local moved since the settle
measured it. Covers a death between any two hub exchanges, a hub read cut
off before the transaction, and an edit or a remap change landing on the
last hub read. Split from ``test_spoke_recovery.py``, whose fixtures it
reuses.

[if] a committed state drops a remap before its repair, or masks an edit [then] fail, [else stop].
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from apps.sync_hub import client
from apps.sync_hub import scheduler as sync_scheduler
from apps.sync_hub.engine_identity_map import prepare_spoke_identity, record_identity_remap
from tests.cloudsync.test_hub_sync import _DEV_A, _T2, _open, _sync, _TestClientTransport
from tests.cloudsync.test_spoke_recovery import (
    _GHOST,
    _LOSER,
    _PLAYLIST,
    _SURVIVOR,
    _a_stale_remap_holding_a_pushed_loser_location,
    _edit_the_moved_location,
    _fields,
    _hub_location_owner,
    _hub_seq,
    _is_live,
    _local_vs_hub,
    _members,
    _overall_digest,
    _seed_two_bare_tracks_on_b,
    _seed_two_distinct_tracks_on_b,
    _WritesOnceBefore,
)
from tests.cloudsync.test_spoke_recovery_attribution import (
    _remap_of,
    _scalar,
    _seed_an_unrelated_track_on_b,
    _write_unstamped,
)

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

_RENAMED = "renamed without a stamp"
_RECOVERY_LOG = "apps.sync_hub.client_recovery"


# ----- helpers ---------------------------------------------------------------


def _kept_remap_advice(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The closing advice of each kept-remap WARNING, in order."""
    return [
        record.getMessage().rsplit("; ", 1)[1].rstrip(".")
        for record in caplog.records
        if record.name == _RECOVERY_LOG and record.getMessage().startswith("kept ")
    ]


def _is_the_loser_bundle_read(params: Mapping[str, str | Sequence[str]]) -> bool:
    return bool(params.get("bundle_stable_ids"))


class _DropsTheBundleRead:
    """A hub link that fails the first loser-bundle read, recovery's last one."""

    def __init__(self, inner: _TestClientTransport) -> None:
        self._inner = inner
        self.dropped = False

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._inner.post(path, payload)

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        if not self.dropped and path.endswith("/pull") and _is_the_loser_bundle_read(params):
            self.dropped = True
            raise client.SyncTransportError("connection reset during the bundle read")
        return self._inner.get(path, params)


class _ObservesCommittedState:
    """A hub link that records the spoke's committed state before every request."""

    def __init__(self, inner: _TestClientTransport, spoke: Path) -> None:
        self._inner = inner
        self._spoke = spoke
        self.seen: list[tuple[bool, str]] = []

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        self.seen.append(_committed_remap_and_owner(self._spoke))
        return self._inner.post(path, payload)

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        self.seen.append(_committed_remap_and_owner(self._spoke))
        return self._inner.get(path, params)


def _committed_remap_and_owner(spoke: Path) -> tuple[bool, str]:
    """What a process dying right now would leave: remap present?, moved row's owner."""
    conn = sqlite3.connect(f"file:{client.state_db_path(spoke)}?mode=ro", uri=True)
    try:
        remap = conn.execute("SELECT 1 FROM sync_identity_remap WHERE loser_pk = ?", (_LOSER,)).fetchone()
        owner = conn.execute("SELECT stable_id FROM track_locations WHERE location_id = 'loc-loser'").fetchone()
        return remap is not None, str(owner[0])
    finally:
        conn.close()


def _add_an_unrelated_remap(spoke_a: Path) -> None:
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _GHOST, _SURVIVOR)
        conn.commit()
    finally:
        conn.close()


def _repoint_the_remap(spoke_a: Path) -> None:
    _write_unstamped(
        spoke_a,
        "UPDATE sync_identity_remap SET survivor_pk = ? WHERE loser_pk = ?",
        (_GHOST, _LOSER),
    )


def _assert_the_loser_landed(spoke_a: Path) -> None:
    conn = _open(spoke_a)
    try:
        assert _is_live(conn, _LOSER), "the loser never landed"
        assert _fields(conn, _LOSER) == {"bpm": "100", "key": '"4A"'}
        assert _members(conn, _PLAYLIST) == [_SURVIVOR, _LOSER]
    finally:
        conn.close()


# ----- tests -----------------------------------------------------------------


def test_a_death_between_any_two_hub_exchanges_leaves_the_remap_or_its_repair(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a death mid-recovery leaves a moved row with no remap to guard it then broken

    Before every hub request of the sync, a second read-only connection
    records the committed state a process dying there would leave behind.
    Between two requests there is only the one retirement transaction,
    which SQLite commits whole or not at all.
    """
    print("if a death mid-recovery leaves a moved row with no remap to guard it then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    observer = _ObservesCommittedState(hub, spoke_a)

    result = client.run_sync(spoke_a, "http://hub.invalid", transport=observer, name="spoke-a")

    assert result.stale_identity_remaps_dropped == 1, "control: the recovery never ran"
    seen = observer.seen
    assert (True, _SURVIVOR) in seen, f"control: never observed before the retirement: {seen}"
    assert (False, _LOSER) in seen, f"control: never observed after the retirement: {seen}"
    assert (False, _SURVIVOR) not in seen, f"a death here leaves the moved row unguarded: {seen}"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)


def test_a_bundle_read_cut_off_keeps_the_remap_and_recovers_next_sync(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a cut-off recovery forgets the remap its guard needs, or stays bricked, then broken"""
    print("if a cut-off recovery forgets the remap its guard needs, or stays bricked, then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    flaky = _DropsTheBundleRead(hub)

    with pytest.raises(client.SyncTransportError, match="bundle read"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=flaky, name="spoke-a")

    assert flaky.dropped, "control: the bundle read was never reached"
    assert _committed_remap_and_owner(spoke_a) == (True, _SURVIVOR), "a cut-off changed the spoke"

    healed = _sync(spoke_a, hub, "spoke-a")

    assert healed.stale_identity_remaps_dropped == 1, "the next sync did not recover"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    assert _LOSER not in _remap_of(spoke_a)
    _assert_the_loser_landed(spoke_a)


def test_a_moved_row_edited_on_the_bundle_read_keeps_the_remap_and_is_refused_next_sync(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if an edit landing during recovery is lost, or later pushed unguarded, then broken

    The edit lands on recovery's last hub read, after every other hub read,
    so only an attribution taken under the write lock can see it.
    """
    print("if an edit landing during recovery is lost, or later pushed unguarded, then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    edit = _WritesOnceBefore(hub, "/pull", lambda: _edit_the_moved_location(spoke_a), when=_is_the_loser_bundle_read)

    with pytest.raises(client.SyncStillMoving, match="local state moved"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the edit never landed on the loser bundle read"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was retired over the edit"
    assert _hub_location_owner(hub_dir) == _LOSER, "the moved row was re-keyed on the hub"
    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        _sync(spoke_a, hub, "spoke-a")
    assert _hub_location_owner(hub_dir) == _LOSER, "the next sync pushed the row unchecked"


def test_a_remap_repointed_during_the_hub_reads_is_not_retired(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a remap that changed after it was proven stale is deleted anyway then broken"""
    print("if a remap that changed after it was proven stale is deleted anyway then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    edit = _WritesOnceBefore(hub, "/pull", lambda: _repoint_the_remap(spoke_a), when=_is_the_loser_bundle_read)

    with pytest.raises(client.SyncStillMoving, match="persisted remaps changed"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the remap never changed on the loser bundle read"
    assert _remap_of(spoke_a).get(_LOSER) == _GHOST, "an unproven remap was deleted"
    assert _hub_location_owner(hub_dir) == _LOSER, "the moved row was re-keyed on the hub"


def test_a_bundle_row_edited_in_a_matching_table_during_the_hub_reads_keeps_the_remap(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a late edit outside the divergent tables is lost to the retirement then broken

    The playlist holding the loser matches the hub, so ``playlists`` is not
    divergent and no row walk covers it, yet its row is in the losers'
    bundle, whose apply would overwrite a same-stamp edit on the exact tie.
    """
    print("if a late edit outside the divergent tables is lost to the retirement then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    rename = "UPDATE playlists SET name = ? WHERE playlist_id = ?"
    edit = _WritesOnceBefore(
        hub,
        "/pull",
        lambda: _write_unstamped(spoke_a, rename, (_RENAMED, _PLAYLIST)),
        when=_is_the_loser_bundle_read,
    )

    with pytest.raises(client.SyncStillMoving, match="local state moved"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the edit never landed on the loser bundle read"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was retired over a late edit"
    name = _scalar(spoke_a, "SELECT name FROM playlists WHERE playlist_id = ?", (_PLAYLIST,))
    assert name == _RENAMED, "the retirement overwrote the late edit"


@pytest.mark.requirement("CSSTATUS-12")
def test_the_scheduler_retries_a_real_moved_proof_instead_of_halting(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a real moved proof halts the CloudSync scheduler then broken

    No stub: the scheduler runs the production ``run_sync`` while another
    spoke's push lands on the loser-bundle read. The settled mismatch must
    reach the scheduler as ``SyncStillMoving``, count as a backoff failure
    and leave it running, and its next round must retire the remap.
    """
    print("if a real moved proof halts the CloudSync scheduler then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _seed_an_unrelated_track_on_b(spoke_b)
    busy = _WritesOnceBefore(hub, "/pull", lambda: _sync(spoke_b, hub, "spoke-b"), when=_is_the_loser_bundle_read)

    raised: list[type[BaseException]] = []

    def sync_fn(data_dir: Path, hub_url: str, name: str | None) -> client.SyncResult:
        try:
            return client.run_sync(data_dir, hub_url, transport=busy, name=name)
        except BaseException as exc:
            raised.append(type(exc))
            raise

    scheduler = sync_scheduler.CloudSyncScheduler(spoke_a, sync_fn=sync_fn, env={})

    moved = scheduler.run_round("http://hub.invalid", "spoke-a")

    assert busy.fired, "control: no other spoke pushed during the proof"
    assert raised == [client.SyncStillMoving], f"run_sync raised {raised} on a moved proof"
    assert moved == "error", f"a moved proof ended the round as {moved!r}"
    assert scheduler.halted_reason is None, "a moved proof halted the scheduler"
    assert scheduler.consecutive_failures == 1, "a moved proof did not back off"
    assert _committed_remap_and_owner(spoke_a) == (True, _SURVIVOR), "retired across hub states"

    quiet = scheduler.run_round("http://hub.invalid", "spoke-a")

    assert quiet == "ok", f"the quiet retry ended as {quiet!r}"
    assert scheduler.consecutive_failures == 0
    assert _remap_of(spoke_a).get(_LOSER) is None, "the quiet retry kept the stale remap"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)


def test_a_moved_proof_behind_an_inconclusive_settle_still_completes_the_sync(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a moved proof turns an inconclusive but completed sync into a failure then broken

    A settle accepted as inconclusive on ``tracks`` already finished the
    sync. When the stale-remap proof that follows spans a hub write, the
    remap is kept and the sync still returns its inconclusive result: only
    a settled mismatch is retried as ``SyncStillMoving``.
    """
    print("if a moved proof turns an inconclusive but completed sync into a failure then broken")
    _seed_two_bare_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
    finally:
        conn.close()
    local, remote = _local_vs_hub(spoke_a, hub_dir)
    assert local.inconclusive_tables(remote) == ("tracks",), "control: not the inconclusive shape"
    _seed_an_unrelated_track_on_b(spoke_b)
    busy = _WritesOnceBefore(hub, "/pull", lambda: _sync(spoke_b, hub, "spoke-b"), when=_is_the_loser_bundle_read)

    result = client.run_sync(spoke_a, "http://hub.invalid", transport=busy, name="spoke-a")

    assert busy.fired, "control: no other spoke pushed during the proof"
    assert result.digest_inconclusive, "control: the settle was not inconclusive"
    assert result.stale_identity_remaps_dropped == 0, "retired across hub states"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was dropped on a moved proof"

    healed = _sync(spoke_a, hub, "spoke-a")

    assert healed.stale_identity_remaps_dropped == 1, "the quiet sync did not prove it again"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)


def test_a_hub_write_during_the_proof_keeps_the_remaps_until_a_quiet_sync(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if a retirement is proven from hub reads that span two hub states then broken

    The hub cannot be locked from a spoke, so the reads are bracketed: a
    second ``GET /digest`` after the last one must show the hub at the seq
    and content the settle compared. Another spoke's push landing on the
    bundle read moves it, so nothing is retired until a sync the hub holds
    still through.
    """
    print("if a retirement is proven from hub reads that span two hub states then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _seed_an_unrelated_track_on_b(spoke_b)
    busy = _WritesOnceBefore(hub, "/pull", lambda: _sync(spoke_b, hub, "spoke-b"), when=_is_the_loser_bundle_read)
    hub_seq_before = _hub_seq(hub_dir)

    with (
        caplog.at_level(logging.WARNING, logger=_RECOVERY_LOG),
        pytest.raises(client.SyncStillMoving, match="hub moved during the proof"),
    ):
        client.run_sync(spoke_a, "http://hub.invalid", transport=busy, name="spoke-a")

    assert busy.fired, "control: no other spoke pushed during the proof"
    assert _kept_remap_advice(caplog) == ["a later quiet sync retries the proof"]
    assert _hub_seq(hub_dir) > hub_seq_before, "control: the other spoke's push never landed"
    assert _committed_remap_and_owner(spoke_a) == (True, _SURVIVOR), "retired across hub states"

    healed = _sync(spoke_a, hub, "spoke-a")

    assert healed.stale_identity_remaps_dropped == 1, "the quiet sync did not recover"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    _assert_the_loser_landed(spoke_a)


def test_any_remap_change_during_the_hub_reads_keeps_every_remap(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a remap graph change the proof never saw lets the retirement proceed then broken

    Survivor reach and attribution follow the whole persisted chain, so a
    pair added beside the stale one on the bundle read must stop it too.
    """
    print("if a remap graph change the proof never saw lets the retirement proceed then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    edit = _WritesOnceBefore(hub, "/pull", lambda: _add_an_unrelated_remap(spoke_a), when=_is_the_loser_bundle_read)

    with pytest.raises(client.SyncStillMoving, match="persisted remaps changed"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the remap graph never changed on the loser bundle read"
    assert _remap_of(spoke_a) == {_LOSER: _SURVIVOR, _GHOST: _SURVIVOR}, "a remap was retired"


def test_a_stored_loser_edited_without_a_stamp_is_not_overwritten_by_the_bundle(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """if the bundle overwrites a held loser row's unstamped edit on the exact tie then broken

    A loser this spoke still stores is held out of its digest, so neither
    the digest check nor the row walk sees its content; only the bundle
    rows themselves, compared to what they would replace, can.
    """
    print("if the bundle overwrites a held loser row's unstamped edit on the exact tie then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        prepare_spoke_identity(conn)
    finally:
        conn.close()
    retitle = "UPDATE tracks SET title = ? WHERE stable_id = ?"
    _write_unstamped(spoke_a, retitle, (_RENAMED, _LOSER))
    hub_seq_before = _hub_seq(hub_dir)

    with (
        caplog.at_level(logging.WARNING, logger=_RECOVERY_LOG),
        pytest.raises(client.SyncDigestMismatch) as refused,
    ):
        _sync(spoke_a, hub, "spoke-a")

    assert refused.value.divergent, "control: the refusal must be the settle's, not the guard's"
    halts = "nothing moved, so sync halts here until the divergence is investigated"
    assert _kept_remap_advice(caplog) == [halts], "a settled refusal promised a retry"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was retired over the edit"
    title = _scalar(spoke_a, "SELECT title FROM tracks WHERE stable_id = ?", (_LOSER,))
    assert title == _RENAMED, "the bundle overwrote the stored loser's unstamped edit"
    assert _hub_seq(hub_dir) == hub_seq_before, "a refused recovery wrote to the hub"


def _is_the_rounds_pull(params: Mapping[str, str | Sequence[str]]) -> bool:
    return not _is_the_loser_bundle_read(params)


def _readd_the_loser_without_a_stamp(spoke_a: Path) -> None:
    """A member naming the stored loser, which holds its whole playlist out."""
    readd = (
        "INSERT INTO playlist_memberships("
        "playlist_id, stable_id, position, updated_at, origin_device_id) "
        "VALUES (?, ?, 2, ?, ?)"
    )
    _write_unstamped(spoke_a, readd, (_PLAYLIST, _LOSER, _T2, _DEV_A))


@pytest.mark.parametrize(
    ("suffix", "when"),
    [("/pull", _is_the_rounds_pull), ("/pull", _is_the_loser_bundle_read)],
    ids=["before-the-settle", "on-the-bundle-read"],
)
def test_a_held_playlist_edited_mid_sync_is_not_replaced_by_the_bundle(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
    suffix: str,
    when: Callable[[Mapping[str, str | Sequence[str]]], bool],
) -> None:
    """if a held playlist's unstamped member edit is replaced by the bundle then broken

    Only a held playlist's members are out of the digest, and a member naming
    a loser this spoke stores holds its playlist whole. Landing mid-sync,
    after this sync's own identity pass, such an edit either holds the
    playlist before the settle measures (the hub never offers a held
    playlist, so the hub's copy and its other members diverge and no loser
    owns them) or moves the digest after it (the lock-time check, with the
    same attribution behind it). Either way the tied playlist row, whose
    apply replaces every member (ADR 04 c5), must not be applied.
    """
    print("if a held playlist's unstamped member edit is replaced by the bundle then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    conn = _open(spoke_a)
    try:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        prepare_spoke_identity(conn)
    finally:
        conn.close()
    hub_seq_before = _hub_seq(hub_dir)
    edit = _WritesOnceBefore(hub, suffix, lambda: _readd_the_loser_without_a_stamp(spoke_a), when)

    if when is _is_the_loser_bundle_read:
        with pytest.raises(client.SyncStillMoving, match="local state moved"):
            client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")
    else:
        with pytest.raises(client.SyncDigestMismatch) as refused:
            client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")
        assert refused.value.divergent, "control: the refusal must be the settle's, not the guard's"

    assert edit.fired, "control: the member edit never landed"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was retired over the edit"
    readded = _scalar(
        spoke_a,
        "SELECT position FROM playlist_memberships WHERE playlist_id = ? AND stable_id = ?",
        (_PLAYLIST, _LOSER),
    )
    assert readded == "2", "the bundle replaced the held playlist's unstamped member edit"
    assert _hub_seq(hub_dir) == hub_seq_before, "a refused recovery wrote to the hub"
