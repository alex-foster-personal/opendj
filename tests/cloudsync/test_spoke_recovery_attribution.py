"""CLOUDSYNC-07: stale-remap recovery runs only when the remaps explain everything.

Retiring a stale remap applies the losers' hub bundles, and an exact-tie
apply defers to the hub. A mismatch with a SECOND cause beside the remap (an
unstamped local edit) would have that edit overwritten, the digests would
then agree, and the sync would report success over lost data. So every
divergent row is attributed, under the same write lock as the retirement;
one the remaps do not explain keeps them and raises the original ADR 04 c6
alarm. Split from ``test_spoke_recovery.py``, whose fixtures it reuses.

[if] recovery masks an unrelated divergence or a clean remap stops healing [then] fail, [else stop].
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from apps.sync_hub import client, client_recovery
from apps.sync_hub.engine_identity_map import load_identity_remap
from tests.cloudsync.test_hub_sync import (
    _DEV_B,
    _T0,
    _open,
    _sync,
    _TestClientTransport,
)
from tests.cloudsync.test_spoke_recovery import (
    _LOSER,
    _SURVIVOR,
    _a_stale_remap_holding_a_pushed_loser_location,
    _hub_location_owner,
    _hub_seq,
    _leave_a_stale_remap_on,
    _overall_digest,
    _seed_two_distinct_tracks_on_b,
    _WritesOnceBefore,
)
from tests.cloudsync.test_track_identity_collapse import _HASH_B, _insert_identified_track

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")

_UNRELATED = "5f0c1d2e3a4b5c6d7e8f90a1b2c3d4e5f6a7b8c9"
_UNSTAMPED_TITLE = "rewritten without a stamp"


# ----- helpers ---------------------------------------------------------------


def _seed_an_unrelated_track_on_b(spoke_b: Path) -> None:
    conn = _open(spoke_b)
    try:
        _insert_identified_track(
            conn,
            _UNRELATED,
            title="unrelated",
            updated_at=_T0,
            origin=_DEV_B,
            content_hash=_HASH_B,
        )
        conn.commit()
    finally:
        conn.close()


def _write_unstamped(spoke: Path, sql: str, params: tuple[str, ...]) -> None:
    """Content changed, stamp and changelog not: the bug the digest exists for."""
    conn = _open(spoke)
    try:
        assert conn.execute(sql, params).rowcount == 1, "control: the edit must hit one row"
        conn.commit()
    finally:
        conn.close()


def _scalar(spoke: Path, sql: str, params: tuple[str, ...]) -> str:
    conn = _open(spoke)
    try:
        return str(conn.execute(sql, params).fetchone()[0])
    finally:
        conn.close()


def _remap_of(spoke: Path) -> dict[str, str]:
    conn = _open(spoke)
    try:
        return load_identity_remap(conn)
    finally:
        conn.close()


# ----- tests -----------------------------------------------------------------


def test_an_unrelated_unstamped_edit_beside_a_stale_remap_raises_and_keeps_both(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a stale remap's retirement overwrites an unrelated unstamped edit then broken"""
    print("if a stale remap's retirement overwrites an unrelated unstamped edit then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _seed_an_unrelated_track_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    _leave_a_stale_remap_on(spoke_a)
    _write_unstamped(spoke_a, "UPDATE tracks SET title = ? WHERE stable_id = ?", (_UNSTAMPED_TITLE, _UNRELATED))
    hub_seq_before = _hub_seq(hub_dir)

    with pytest.raises(client.SyncDigestMismatch, match="tracks"):
        _sync(spoke_a, hub, "spoke-a")

    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was dropped over another cause"
    title = _scalar(spoke_a, "SELECT title FROM tracks WHERE stable_id = ?", (_UNRELATED,))
    assert title == _UNSTAMPED_TITLE, "the retirement overwrote the unrelated edit"
    assert _hub_seq(hub_dir) == hub_seq_before, "a refused recovery wrote to the hub"


def test_an_unstamped_edit_to_a_moved_row_is_not_explained_by_its_remap(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a moved row differing by more than stable_id counts as the remap's then broken"""
    print("if a moved row differing by more than stable_id counts as the remap's then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _write_unstamped(
        spoke_a,
        "UPDATE track_locations SET available = 0 WHERE location_id = ?",
        ("loc-loser",),
    )

    with pytest.raises(client.SyncDigestMismatch, match="track_locations"):
        _sync(spoke_a, hub, "spoke-a")

    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was dropped over another cause"
    available = _scalar(spoke_a, "SELECT available FROM track_locations WHERE location_id = ?", ("loc-loser",))
    assert available == "0", "the retirement overwrote the unstamped edit to the moved row"
    assert _hub_location_owner(hub_dir) == _LOSER, "the moved row was re-keyed on the hub"


def test_a_moved_row_with_nothing_else_diverging_is_explained_and_heals(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if a row the remap rewrote in place blocks an otherwise clean recovery then broken

    Positive control for the attribution: the moved location differs from
    the hub ONLY by ``stable_id``, and the loser's fields, vendor id, track
    row and duplicate membership are hub-only rows of the loser's bundle.
    """
    print("if a row the remap rewrote in place blocks an otherwise clean recovery then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    assert _overall_digest(spoke_a) != _overall_digest(hub_dir), "control: the spoke must diverge"

    result = _sync(spoke_a, hub, "spoke-a")

    assert result.stale_identity_remaps_dropped == 1, "the attribution refused a clean recovery"
    assert _overall_digest(spoke_a) == _overall_digest(hub_dir)
    owner = _scalar(spoke_a, "SELECT stable_id FROM track_locations WHERE location_id = ?", ("loc-loser",))
    assert owner == _LOSER, "the moved location did not return to its loser"


def test_an_unrelated_edit_landing_after_the_hub_reads_is_still_attributed(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path
) -> None:
    """if an unstamped edit landing between attribution and retirement is lost then broken

    The edit lands on recovery's last hub read, the losers' bundle. An
    attribution walked before that read never sees it, and the exact-tie
    apply then overwrites it with the digests agreeing afterwards.
    """
    print("if an unstamped edit landing between attribution and retirement is lost then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _seed_an_unrelated_track_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    _leave_a_stale_remap_on(spoke_a)
    edit = _WritesOnceBefore(
        hub,
        "/pull",
        lambda: _write_unstamped(
            spoke_a,
            "UPDATE tracks SET title = ? WHERE stable_id = ?",
            (_UNSTAMPED_TITLE, _UNRELATED),
        ),
        when=lambda params: bool(params.get("bundle_stable_ids")),
    )
    hub_seq_before = _hub_seq(hub_dir)

    with pytest.raises(client.SyncStillMoving, match="local state moved"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=edit, name="spoke-a")

    assert edit.fired, "control: the edit never landed on the loser bundle read"
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR, "the remap was retired over another cause"
    title = _scalar(spoke_a, "SELECT title FROM tracks WHERE stable_id = ?", (_UNRELATED,))
    assert title == _UNSTAMPED_TITLE, "the retirement overwrote the late unrelated edit"
    assert _hub_seq(hub_dir) == hub_seq_before, "a refused recovery wrote to the hub"


# ----- keep-path log (OBS-5371 / OPEN-DJ-BE-78) --------------------------------


_RECOVERY_LOG = "apps.sync_hub.client_recovery"


@pytest.mark.requirement("OBS-5371")
def test_kept_stale_remap_message_samples_pairs_not_the_whole_list() -> None:
    """[if] a 161-pair keep dumps every hash into the log [then] broken, [else stop]."""
    stale = [(f"{index:040x}", f"{index + 1000:040x}") for index in range(161)]
    refusal = "the hub moved during the proof (seq 10 -> 11)"
    message = client_recovery.kept_stale_remap_message(stale, refusal)
    assert "kept 161 stale identity remap(s): " in message
    assert refusal in message
    assert stale[0][0] in message
    assert stale[2][0] in message
    assert stale[3][0] not in message
    assert stale[-1][0] not in message


@pytest.mark.requirement("OBS-5371")
def test_a_refused_stale_remap_keep_is_warning_not_error(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[if] refused remap keep is ERROR or hides the mismatch [then] broken, [else stop]."""
    print("if refused remap keep is ERROR or hides the mismatch then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    _seed_an_unrelated_track_on_b(spoke_b)
    _sync(spoke_b, hub, "spoke-b")
    _sync(spoke_a, hub, "spoke-a")
    _leave_a_stale_remap_on(spoke_a)
    _write_unstamped(spoke_a, "UPDATE tracks SET title = ? WHERE stable_id = ?", (_UNSTAMPED_TITLE, _UNRELATED))
    caplog.set_level(logging.DEBUG, logger=_RECOVERY_LOG)

    with pytest.raises(client.SyncDigestMismatch, match="tracks"):
        _sync(spoke_a, hub, "spoke-a")

    kept = [
        record
        for record in caplog.records
        if record.name == _RECOVERY_LOG and "stale identity remap" in record.getMessage()
    ]
    assert len(kept) == 1, [record.getMessage() for record in caplog.records]
    assert kept[0].levelno == logging.WARNING
    message = kept[0].getMessage()
    assert "are not the remaps' doing" in message
    assert message.startswith("kept 1 stale identity remap(s): ")
    assert _remap_of(spoke_a).get(_LOSER) == _SURVIVOR
