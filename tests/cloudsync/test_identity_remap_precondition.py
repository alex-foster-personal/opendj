"""CLOUDSYNC-07: close the guard-read/push race through the real hub transaction.

[if] a hub verdict flips before apply [then] reject moved rows and alarm, [else stop].
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import machine_identity, sync_stamp
from apps.sync_hub import capabilities, client, client_recovery, engine, protocol
from apps.sync_hub.client_transport_ops import _push_body, _push_in_batches
from apps.sync_hub.engine_identity_map import load_identity_remap, record_identity_remap
from apps.sync_hub.identity_remap_precondition import (
    contradicted_pairs,
    pairs_from_wire,
    pairs_to_wire,
    split_offer,
)
from apps.sync_hub.transport import API_PREFIX, HubTransport, SyncTransportError
from tests.cloudsync.test_hub_sync import _open, _seed_common_track, _TestClientTransport
from tests.cloudsync.test_spoke_recovery import (
    _GHOST,
    _LOSER,
    _SURVIVOR,
    _a_stale_remap_holding_a_pushed_loser_location,
    _edit_the_moved_location,
    _hub_location_owner,
    _leave_a_stale_remap_on,
    _seed_two_distinct_tracks_on_b,
    _WritesOnceBefore,
)

pytestmark = pytest.mark.requirement("CLOUDSYNC-07")


class _ObservedHub:
    """Observe real requests; optionally hide one token to emulate an older hello."""

    def __init__(self, inner: HubTransport, *, old: bool = False, split: bool = False) -> None:
        self.inner = inner
        self.old = old
        self.split = split
        self.pushes: list[Mapping[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.hellos: list[dict[str, Any]] = []
        self.gets: list[str] = []

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if path.endswith("/push"):
            self.pushes.append(payload)
            if self.old:
                assert "identity_remap_pairs" not in payload
            if self.split and len(payload["rows"]) > 1:
                raise SyncTransportError("proxy body limit", status_code=413)
        answer = self.inner.post(path, payload)
        if path.endswith("/hello"):
            if self.old:
                answer["capabilities"] = [
                    token for token in answer["capabilities"]
                    if token != capabilities.IDENTITY_REMAP_PRECONDITION_V1
                ]
            self.hellos.append(answer)
        if path.endswith("/push"):
            self.answers.append(answer)
        return answer

    def get(self, path: str, params: Mapping[str, str | Sequence[str]]) -> dict[str, Any]:
        self.gets.append(path)
        return self.inner.get(path, params)


class _WritesOnceBeforePost(_ObservedHub):
    """Run ``write`` once, just before the first POST whose path ends with ``suffix``."""

    def __init__(self, inner: HubTransport, suffix: str, write: Callable[[], None]) -> None:
        super().__init__(inner)
        self.suffix = suffix
        self.write = write
        self.fired = False
        self.watermark_at_push: Any = None
        self.gets_at_push = 0

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not self.fired and path.endswith(self.suffix):
            self.fired = True
            self.gets_at_push = len(self.gets)
            self.write()
        return super().post(path, payload)


@pytest.mark.parametrize("settle", [False, True], ids=["first-round", "settle-round"])
def test_verdict_flip_after_guard_rejects_moved_rows_and_keeps_fence(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path, settle: bool
) -> None:
    """if the verdict flips after GET and a moved row lands or its fence advances then broken"""
    print("if the verdict flips after GET and a moved row lands or its fence advances then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    with closing(_open(hub_dir)) as conn:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()

    def flip() -> None:
        # Capture the fence at the exact push, including any earlier settle round.
        with closing(_open(spoke_a)) as conn:
            wrapped.watermark_at_push = conn.execute("SELECT * FROM sync_state").fetchall()
        with closing(_open(hub_dir)) as conn:
            conn.execute("DELETE FROM sync_identity_remap WHERE loser_pk = ?", (_LOSER,))
            conn.commit()

    def edit_for_push() -> None:
        _edit_the_moved_location(spoke_a)
        _seed_common_track((spoke_a,), "unrelated-new-track")

    inner: HubTransport = hub
    if settle:
        inner = _WritesOnceBefore(hub, "/digest", edit_for_push)
    else:
        edit_for_push()
    wrapped = _WritesOnceBeforePost(inner, "/push", flip)
    with pytest.raises(client.SyncDigestMismatch, match="contradicted") as alarm:
        client.run_sync(spoke_a, "http://hub.invalid", transport=wrapped, name="spoke-a")
    progress = alarm.value.progress
    assert progress is not None
    assert progress.accepted == sum(answer["accepted"] for answer in wrapped.answers)
    assert progress.rejected == sum(answer["rejected"] for answer in wrapped.answers)
    assert progress.pushed == sum(len(body["rows"]) for body in wrapped.pushes)
    assert progress.accepted >= 1
    assert progress.rounds == int(settle)
    assert "already committed" in str(alarm.value)
    assert wrapped.fired, "the pre-push guard fired before the POST race was exercised"
    assert "ADR 04 c6" in str(alarm.value)
    assert len(wrapped.gets) == wrapped.gets_at_push, "pull ran after the contradiction"
    assert _hub_location_owner(hub_dir) == _LOSER
    assert wrapped.answers[-1]["identity_rejects"] == []
    assert pairs_from_wire(wrapped.answers[-1]["identity_remaps_contradicted"]) == [(_LOSER, _SURVIVOR)]
    assert wrapped.answers[-1]["rejected_rows"] == [{
        "table": "track_locations", "pk": ["loc-loser"], "reason": "identity_remap_contradicted"
    }]
    assert wrapped.answers[-1]["rejected"] == 1
    with closing(_open(spoke_a)) as conn:
        assert load_identity_remap(conn).get(_LOSER) == _SURVIVOR
        assert conn.execute("SELECT * FROM sync_state").fetchall() == wrapped.watermark_at_push
    with closing(_open(hub_dir)) as conn:
        assert conn.execute(
            "SELECT available FROM track_locations WHERE location_id = 'loc-loser'"
        ).fetchone() == (1,), "even the moved row's non-key bytes must remain untouched"


def test_older_hub_omits_claims_but_keeps_the_existing_guard(
    hub: _TestClientTransport, spoke_a: Path, spoke_b: Path
) -> None:
    """if an older hub sees remap claims or bypasses the guard-at-read-time then broken"""
    print("if an older hub sees remap claims or bypasses the guard-at-read-time then broken")
    old = _ObservedHub(hub, old=True)
    _seed_two_distinct_tracks_on_b(spoke_b)
    client.run_sync(spoke_b, "http://hub.invalid", transport=old, name="spoke-b")
    client.run_sync(spoke_a, "http://hub.invalid", transport=old, name="spoke-a")
    # A non-contradicted remap must still have moved children to offer, so omission
    # proves capability gating rather than simply the lack of local remaps.
    with closing(_open(spoke_a)) as conn:
        record_identity_remap(conn, {}, _GHOST, _SURVIVOR)
        conn.commit()
    _edit_the_survivor_field(spoke_a)
    client.run_sync(spoke_a, "http://hub.invalid", transport=old, name="spoke-a")
    assert old.pushes and all("identity_remap_pairs" not in body for body in old.pushes)
    assert all(capabilities.IDENTITY_REMAP_PRECONDITION_V1 not in h["capabilities"] for h in old.hellos)
    _leave_a_stale_remap_on(spoke_a)
    _edit_the_survivor_field(spoke_a)
    with pytest.raises(client.SyncDigestMismatch, match="refusing to push"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=old, name="spoke-a")


def _edit_the_survivor_field(spoke_a: Path) -> None:
    with closing(_open(spoke_a)) as conn:
        # Use the production stamp/log path so a fenced offer sees the edit.
        stamp = sync_stamp.stamp_and_log(
            conn, "track_fields", (_SURVIVOR, "bpm"), machine_identity.get_or_create_machine_id(spoke_a)
        )
        conn.execute(
            "UPDATE track_fields SET value_json = '129', updated_at = ?, modified_at = ?, origin_device_id = ? "
            "WHERE stable_id = ? AND field_name = 'bpm'", (stamp.updated_at, stamp.updated_at, stamp.origin_device_id, _SURVIVOR)
        )
        conn.commit()


@pytest.mark.parametrize("claims", [False, True], ids=["old-spoke", "new-spoke"])
def test_hub_checks_only_claimed_children_and_applies_other_rows(
    hub: _TestClientTransport, hub_dir: Path, spoke_a: Path, spoke_b: Path, claims: bool
) -> None:
    """if claims reject tracks or unrelated rows, or old spokes get a new refusal then broken"""
    print("if claims reject tracks or unrelated rows, or old spokes get a new refusal then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _edit_the_moved_location(spoke_a)
    with closing(_open(spoke_a)) as conn:
        stamp = sync_stamp.stamp_and_log(
            conn, "tracks", (_SURVIVOR,), machine_identity.get_or_create_machine_id(spoke_a)
        )
        conn.execute(
            "UPDATE tracks SET title = 'survivor edit', updated_at = ?, origin_device_id = ? "
            "WHERE stable_id = ?", (stamp.updated_at, stamp.origin_device_id, _SURVIVOR)
        )
        conn.commit()
        # Full offer includes unrelated fields/playlists and the survivor track.
        offer = engine.spoke_push(conn, watermark=engine.Watermark(peer="unused"))
        body = _push_body(
            machine_identity.get_or_create_machine_id(spoke_a),
            [row.to_wire() for row in offer.rows],
            [m.to_wire() for m in engine.machines_snapshot(conn)],
            identity_remap_pairs=[(_LOSER, _SURVIVOR)] if claims else (),
        )
    answer = hub.post(f"{API_PREFIX}/push", body)
    rejected = [r for r in answer["rejected_rows"] if r["reason"] == "identity_remap_contradicted"]
    if claims:
        assert rejected and all(r["table"] != "tracks" for r in rejected)
        assert answer["identity_rejects"] == []
        assert answer["accepted"] >= 1
        with closing(_open(hub_dir)) as conn:
            assert conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (_SURVIVOR,)).fetchone() == ("survivor edit",)
        assert _hub_location_owner(hub_dir) == _LOSER
        assert answer["accepted"] + answer["rejected"] + answer["quarantined"] == len(offer.rows)
    else:
        assert "identity_remap_pairs" not in body
        assert rejected == [] and answer["identity_remaps_contradicted"] == []
        assert _hub_location_owner(hub_dir) == _SURVIVOR


def test_hello_advertises_the_transactional_precondition(
    hub: _TestClientTransport, spoke_a: Path
) -> None:
    """if hello fails to advertise the implemented remap capability then broken"""
    print("if hello fails to advertise the implemented remap capability then broken")
    observed = _ObservedHub(hub)
    client.run_sync(spoke_a, "http://hub.invalid", transport=observed, name="spoke-a")
    assert capabilities.IDENTITY_REMAP_PRECONDITION_V1 in capabilities.THIS_BUILD
    assert capabilities.IDENTITY_REMAP_PRECONDITION_V1 in observed.hellos[0]["capabilities"]
    assert not capabilities.understands_identity_remap_precondition(None)
    assert not capabilities.understands_identity_remap_precondition([])


def test_claims_and_contradictions_survive_batches_and_recursive_proxy_splits(
    hub: _TestClientTransport, spoke_a: Path, spoke_b: Path
) -> None:
    """if a batch or recursive split loses claims or contradiction answers then broken"""
    print("if a batch or recursive split loses claims or contradiction answers then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _edit_the_moved_location(spoke_a)
    proxy = _ObservedHub(hub, split=True)
    with closing(_open(spoke_a)) as conn:
        offer = engine.spoke_push(conn, watermark=engine.Watermark(peer="unused"))
        outcome = _push_in_batches(
            proxy, machine_identity.get_or_create_machine_id(spoke_a), offer.rows,
            engine.machines_snapshot(conn), batch_rows=4,
            identity_remap_pairs=[(_LOSER, _SURVIVOR)],
        )
    assert len(proxy.pushes) > len(proxy.answers) > 4
    assert all(body["identity_remap_pairs"] == pairs_to_wire([(_LOSER, _SURVIVOR)]) for body in proxy.pushes)
    assert (_LOSER, _SURVIVOR) in outcome.identity_remaps_contradicted
    assert any(row.reason == "identity_remap_contradicted" for row in outcome.rejected_rows)
    assert outcome.accepted + outcome.rejected == len(offer.rows)


@pytest.mark.parametrize("state", ["live", "absent", "tombstone", "remapped"])
def test_only_independently_live_losers_contradict(
    spoke_b: Path, state: str
) -> None:
    """if an absent, tombstoned, or remapped loser contradicts a claim then broken"""
    print("if an absent, tombstoned, or remapped loser contradicts a claim then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    with closing(_open(spoke_b)) as conn:
        loser = _GHOST if state == "absent" else _LOSER
        if state == "tombstone":
            conn.execute("UPDATE tracks SET deleted_at = updated_at WHERE stable_id = ?", (_LOSER,))
        if state == "remapped":
            record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        assert contradicted_pairs(conn, [(loser, _SURVIVOR)]) == (
            [(_LOSER, _SURVIVOR)] if state == "live" else []
        )


def test_chain_claims_name_the_terminal_and_membership_is_rejected_as_a_unit(spoke_b: Path) -> None:
    """if chain-terminal children or whole playlist bundles escape the check then broken"""
    print("if chain-terminal children or whole playlist bundles escape the check then broken")
    with closing(_open(spoke_b)) as conn:
        remap: dict[str, str] = {}
        record_identity_remap(conn, remap, _LOSER, _GHOST)
        record_identity_remap(conn, remap, _GHOST, _SURVIVOR)
        rows = [
            protocol.RowChange("tracks", (_SURVIVOR,), {"stable_id": _SURVIVOR}),
            protocol.RowChange("playlists", ("playlist",), {}, members=({"stable_id": _SURVIVOR},)),
            protocol.RowChange("track_fields", (_GHOST, "bpm"), {"stable_id": _GHOST}),
            protocol.RowChange("track_fields", ("unrelated", "bpm"), {"stable_id": "unrelated"}),
        ]
        pairs = client_recovery.remap_pairs_the_offer_relies_on(conn, rows)
        assert pairs == sorted([(_LOSER, _GHOST), (_LOSER, _SURVIVOR), (_GHOST, _SURVIVOR)])
        kept, rejected = split_offer(rows, [(_LOSER, _SURVIVOR)])
        assert kept == [rows[0], rows[2], rows[3]]
        assert [(row.table, row.pk) for row in rejected] == [("playlists", ("playlist",))]
