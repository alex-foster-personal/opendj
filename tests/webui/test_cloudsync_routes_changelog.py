"""CloudSync routes: local_changelog and hub convergence (round 2 finding N1a).

Regression one-liners:
  - if a PUT policy / playlist-pin does not append to local_changelog then broken
  - if a UI policy edit does not reach the hub, or the sync after it raises
    SyncDigestMismatch, then broken (round 2 finding N1a)
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.shared.state import sync_stamp
from apps.sync_hub import client as sync_client
from apps.sync_hub import service as sync_service
from tests.webui.cloudsync_routes_fixtures import (
    _HubTransport,
    _changelog_entries,
    _hub_rows,
    _make_client,
    _registered_machine_id,
    _seed_state_db,
    _spoke_data_dir,
)

pytestmark = pytest.mark.rb_parity


@pytest.fixture
def state_db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state" / "state.db"
    _seed_state_db(path)
    return path


@pytest.fixture
def client(state_db_path: Path) -> Iterator[TestClient]:
    with _make_client(state_db_path) as c:
        yield c


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_HubTransport]:
    monkeypatch.delenv("MDT_IS_HUB", raising=False)
    hub_dir = tmp_path / "hub"
    app = FastAPI()
    app.state.state_db_path = str(sync_client.state_db_path(hub_dir))
    app.state.sync_hub_data_dir = str(hub_dir)
    app.state.sync_hub_machine_name = "cloudsync-routes-hub"
    app.include_router(sync_service.router, prefix="/api/v1")
    with TestClient(app) as http:
        yield _HubTransport(http)


def test_put_policy_appends_to_the_local_changelog(
    client: TestClient,
    state_db_path: Path,
):
    """The direct N1a assertion, with no hub involved."""
    machine_id = _registered_machine_id(client)
    assert _changelog_entries(state_db_path, "sync_policies") == []

    client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": "audio",
            "mode": "pinned",
        },
    )

    entries = _changelog_entries(state_db_path, "sync_policies")
    assert len(entries) == 1, (
        "a sync_policies write with no local_changelog entry is never offered "
        "to the hub, and the machine then fails its digest compare forever"
    )
    row_pk, updated_at, origin = entries[0]
    assert json.loads(row_pk) == [machine_id, "audio"]
    assert sync_stamp.to_canonical(updated_at) == updated_at
    assert origin == machine_id

    stored = (
        sqlite3.connect(str(state_db_path)).execute("SELECT updated_at, origin_device_id FROM sync_policies").fetchone()
    )
    assert stored == (updated_at, origin), "the changelog must name the stamp the row actually carries"


def test_put_playlist_pin_appends_to_the_local_changelog(
    client: TestClient,
    state_db_path: Path,
):
    machine_id = _registered_machine_id(client)
    client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": machine_id,
            "playlist_id": "cs-pl-001",
            "mode": "pinned",
        },
    )
    entries = _changelog_entries(state_db_path, "playlist_pins")
    assert len(entries) == 1
    assert json.loads(entries[0][0]) == [machine_id, "cs-pl-001"]


def test_a_ui_policy_edit_reaches_the_hub_and_the_digest_converges(
    client: TestClient,
    state_db_path: Path,
    hub: _HubTransport,
    tmp_path: Path,
):
    """The b1 probe end to end: UI write, sync, converge.

    Before the fix this raised ``SyncDigestMismatch`` on every attempt and the
    hub's ``sync_policies`` stayed empty. The first sync here is what makes it
    a real reproduction rather than an accident of the unfenced full offer:
    it establishes the push watermark, so the second sync can only see the
    policy row through ``local_changelog``.
    """
    machine_id = _registered_machine_id(client)
    data_dir = _spoke_data_dir(state_db_path)

    sync_client.run_sync(data_dir, "http://hub.invalid", transport=hub)

    put = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": "stem_bundle",
            "mode": "cached",
            "cache_budget_mb": 4096,
        },
    )
    assert put.status_code == 200

    # Raises SyncDigestMismatch if the two sides still disagree afterwards.
    result = sync_client.run_sync(data_dir, "http://hub.invalid", transport=hub)
    assert result.pushed >= 1

    assert _hub_rows(
        tmp_path,
        "SELECT machine_id, asset_kind, mode, cache_budget_mb FROM sync_policies",
    ) == [(machine_id, "stem_bundle", "cached", 4096)]

    # And a third sync is a clean no-op, not a permanent re-offer.
    settled = sync_client.run_sync(data_dir, "http://hub.invalid", transport=hub)
    assert settled.pushed == 0


def test_a_ui_playlist_pin_reaches_the_hub_and_the_digest_converges(
    client: TestClient,
    state_db_path: Path,
    hub: _HubTransport,
    tmp_path: Path,
):
    machine_id = _registered_machine_id(client)
    data_dir = _spoke_data_dir(state_db_path)

    sync_client.run_sync(data_dir, "http://hub.invalid", transport=hub)

    put = client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": machine_id,
            "playlist_id": "cs-pl-001",
            "mode": "pinned",
        },
    )
    assert put.status_code == 200

    sync_client.run_sync(data_dir, "http://hub.invalid", transport=hub)

    assert _hub_rows(
        tmp_path,
        "SELECT machine_id, playlist_id, mode FROM playlist_pins",
    ) == [(machine_id, "cs-pl-001", "pinned")]


def test_the_router_and_the_sync_client_agree_on_this_machine(
    client: TestClient,
    state_db_path: Path,
):
    """One host, one identity.

    ``machines.name`` is UNIQUE, so a router that minted its id from a second
    data dir would register a second row under this hostname and 409. The
    router's origin must be the id every other writer stamps with.
    """
    machine_id = _registered_machine_id(client)
    conn = sqlite3.connect(str(state_db_path))
    try:
        assert sync_stamp.local_machine_id(conn) == machine_id
        assert conn.execute("SELECT COUNT(*) FROM machines").fetchone()[0] == 1
    finally:
        conn.close()
