"""SYNCEXPORT: sync_hub regression for hub identity remap precondition rejects.

[if] stale remap claims apply or identities change [then] fail, [else stop].
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from apps.shared.state import machine_identity, sync_stamp
from apps.sync_hub import client, engine
from apps.sync_hub.client_transport_ops import _push_body
from apps.sync_hub.engine_identity_map import load_identity_remap, record_identity_remap
from apps.sync_hub.identity_remap_precondition import (
    contradicted_pairs,
    pairs_from_wire,
)
from apps.sync_hub.rejected_rows import REASON_IDENTITY_REMAP_CONTRADICTED
from apps.sync_hub.transport import API_PREFIX, HubTransport
from tests.cloudsync.test_hub_sync import _open, _TestClientTransport
from tests.cloudsync.test_spoke_recovery import (
    _GHOST,
    _LOSER,
    _SURVIVOR,
    _a_stale_remap_holding_a_pushed_loser_location,
    _edit_the_moved_location,
    _hub_location_owner,
    _seed_two_distinct_tracks_on_b,
)

pytest_plugins = ["tests.cloudsync.test_hub_sync"]

pytestmark = pytest.mark.requirement("SYNCEXPORT-13456")


class _WritesOnceBeforePost:
    """Run ``write`` once, just before the first POST whose path ends with ``suffix``."""

    def __init__(self, inner: HubTransport, suffix: str, write: Callable[[], None]) -> None:
        self.inner = inner
        self.suffix = suffix
        self.write = write
        self.fired = False
        self.gets: list[str] = []
        self.gets_at_push = 0
        self.watermark_at_push: Any = None
        self.answers: list[dict[str, Any]] = []

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.fired and path.endswith(self.suffix):
            self.fired = True
            self.gets_at_push = len(self.gets)
            self.write()
        answer = self.inner.post(path, payload)
        if path.endswith("/push"):
            self.answers.append(answer)
        return answer

    def get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        self.gets.append(path)
        return self.inner.get(path, params)


def test_matching_precondition_allows_non_moved_rows(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
) -> None:
    """if matching claims contradict moved rows or block unrelated applies then broken"""
    print("if matching claims contradict moved rows or block unrelated applies then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    with closing(_open(hub_dir)) as conn:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
    _edit_the_moved_location(spoke_a)
    with closing(_open(spoke_a)) as conn:
        stamp = sync_stamp.stamp_and_log(
            conn, "tracks", (_SURVIVOR,), machine_identity.get_or_create_machine_id(spoke_a)
        )
        conn.execute(
            "UPDATE tracks SET title = 'survivor hub edit', updated_at = ?, origin_device_id = ? WHERE stable_id = ?",
            (stamp.updated_at, stamp.origin_device_id, _SURVIVOR),
        )
        conn.commit()
        offer = engine.spoke_push(conn, watermark=engine.Watermark(peer="unused"))
        body = _push_body(
            machine_identity.get_or_create_machine_id(spoke_a),
            [row.to_wire() for row in offer.rows],
            [m.to_wire() for m in engine.machines_snapshot(conn)],
            identity_remap_pairs=[(_LOSER, _SURVIVOR)],
        )
    answer = hub.post(f"{API_PREFIX}/push", body)
    contradicted = [r for r in answer["rejected_rows"] if r["reason"] == REASON_IDENTITY_REMAP_CONTRADICTED]
    assert contradicted == []
    assert answer["identity_remaps_contradicted"] == []
    assert answer["accepted"] >= 1
    assert _hub_location_owner(hub_dir) == _SURVIVOR
    with closing(_open(hub_dir)) as conn:
        assert conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (_SURVIVOR,)).fetchone() == (
            "survivor hub edit",
        )


def test_stale_precondition_rejects_moved_rows_only(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
) -> None:
    """if stale claims apply moved rows or reject survivor tracks then broken"""
    print("if stale claims apply moved rows or reject survivor tracks then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    _edit_the_moved_location(spoke_a)
    with closing(_open(spoke_a)) as conn:
        offer = engine.spoke_push(conn, watermark=engine.Watermark(peer="unused"))
        body = _push_body(
            machine_identity.get_or_create_machine_id(spoke_a),
            [row.to_wire() for row in offer.rows],
            [m.to_wire() for m in engine.machines_snapshot(conn)],
            identity_remap_pairs=[(_LOSER, _SURVIVOR)],
        )
    answer = hub.post(f"{API_PREFIX}/push", body)
    rejected = [r for r in answer["rejected_rows"] if r["reason"] == REASON_IDENTITY_REMAP_CONTRADICTED]
    assert rejected
    assert all(r["table"] != "tracks" for r in rejected)
    assert pairs_from_wire(answer["identity_remaps_contradicted"]) == [(_LOSER, _SURVIVOR)]
    assert answer["identity_rejects"] == []
    assert _hub_location_owner(hub_dir) == _LOSER


def test_rejected_remap_leaves_identities_unchanged(
    hub: _TestClientTransport,
    hub_dir: Path,
    spoke_a: Path,
    spoke_b: Path,
) -> None:
    """if a rejected stale remap changes hub keys, spoke remap, or the fence then broken"""
    print("if a rejected stale remap changes hub keys, spoke remap, or the fence then broken")
    _a_stale_remap_holding_a_pushed_loser_location(hub, spoke_a, spoke_b)
    with closing(_open(hub_dir)) as conn:
        record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()

    def flip() -> None:
        with closing(_open(spoke_a)) as conn:
            wrapped.watermark_at_push = conn.execute("SELECT * FROM sync_state").fetchall()
        with closing(_open(hub_dir)) as conn:
            conn.execute("DELETE FROM sync_identity_remap WHERE loser_pk = ?", (_LOSER,))
            conn.commit()

    _edit_the_moved_location(spoke_a)
    wrapped = _WritesOnceBeforePost(hub, "/push", flip)
    with pytest.raises(client.SyncDigestMismatch, match="contradicted"):
        client.run_sync(spoke_a, "http://hub.invalid", transport=wrapped, name="spoke-a")
    assert wrapped.fired
    assert _hub_location_owner(hub_dir) == _LOSER
    assert wrapped.answers[-1]["identity_rejects"] == []
    assert pairs_from_wire(wrapped.answers[-1]["identity_remaps_contradicted"]) == [(_LOSER, _SURVIVOR)]
    with closing(_open(spoke_a)) as conn:
        assert load_identity_remap(conn).get(_LOSER) == _SURVIVOR
        assert conn.execute("SELECT * FROM sync_state").fetchall() == wrapped.watermark_at_push


@pytest.mark.parametrize("state", ["live", "absent", "tombstone", "remapped"])
def test_hub_predicate_only_contradicts_independently_live_losers(
    spoke_b: Path,
    state: str,
) -> None:
    """if tombstoned or remapped losers contradict matching hub claims then broken"""
    print("if tombstoned or remapped losers contradict matching hub claims then broken")
    _seed_two_distinct_tracks_on_b(spoke_b)
    with closing(_open(spoke_b)) as conn:
        loser = _GHOST if state == "absent" else _LOSER
        if state == "tombstone":
            conn.execute("UPDATE tracks SET deleted_at = updated_at WHERE stable_id = ?", (_LOSER,))
        if state == "remapped":
            record_identity_remap(conn, {}, _LOSER, _SURVIVOR)
        conn.commit()
        assert contradicted_pairs(conn, [(loser, _SURVIVOR)]) == ([(_LOSER, _SURVIVOR)] if state == "live" else [])
