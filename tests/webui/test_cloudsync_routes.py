"""CloudSync config router tests (LANE config-ui, private-path-redacted D5).

Self-contained: every test builds its OWN tmp state.db (real v6 migrations)
so nothing here touches the repo's live state.db or another lane's fixtures.
Cloudsync routes mount through ``app_wiring`` on ``create_app()``; these
tests only need a real ``SqliteBackend`` and ``state_db_path``.

Regression one-liners:
  - if GET /cloudsync/machines does not self-register this process's machine then broken
  - if GET /cloudsync/machines is not idempotent (no duplicate rows on repeat calls) then broken
  - if PUT /cloudsync/policies does not round-trip via GET /cloudsync/policies then broken
  - if PUT /cloudsync/policies for an unknown machine_id does not 404 MACHINE_NOT_FOUND then broken
  - if PUT /cloudsync/playlist-pins does not join playlist_name on readback then broken
  - if PUT /cloudsync/playlist-pins for an unknown playlist_id does not 404
    PLAYLIST_NOT_FOUND then broken
  - if GET /cloudsync/overview miscounts pinned vs unhydrated-pinned tracks then broken
  - if a missing state.db does not 503 CLOUDSYNC_DB_UNAVAILABLE then broken
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from tests.webui.cloudsync_routes_fixtures import (
    _HubTransport,
    _make_client,
    _registered_machine_id,
    _seed_state_db,
    _spoke_data_dir,
)

pytestmark = pytest.mark.rb_parity

# Public entry point: sibling tests import these names from this module.
__all__ = [
    "_HubTransport",
    "_make_client",
    "_registered_machine_id",
    "_seed_state_db",
    "_spoke_data_dir",
]


@pytest.fixture
def state_db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state" / "state.db"
    _seed_state_db(path)
    return path


@pytest.fixture
def client(state_db_path: Path) -> Iterator[TestClient]:
    with _make_client(state_db_path) as c:
        yield c


# ----------------------------------------------------------- machines


def test_list_machines_self_registers(client: TestClient):
    r = client.get("/api/v1/cloudsync/machines")
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 1
    machine = rows[0]
    assert machine["name"]
    assert machine["platform"] in ("macos", "windows", "linux")
    assert machine["is_hub"] is False
    assert len(machine["machine_id"]) == 32


def test_list_machines_is_idempotent(client: TestClient):
    first = client.get("/api/v1/cloudsync/machines").json()
    second = client.get("/api/v1/cloudsync/machines").json()
    assert len(second) == 1
    assert first[0]["machine_id"] == second[0]["machine_id"]
    assert first[0]["first_seen"] == second[0]["first_seen"]


# ----------------------------------------------------------- policies


def test_put_policy_round_trips_via_get(client: TestClient):
    machine_id = _registered_machine_id(client)
    put = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": "stem_bundle",
            "mode": "cached",
            "cache_budget_mb": 2048,
        },
    )
    assert put.status_code == 200
    body = put.json()
    assert body["mode"] == "cached"
    assert body["cache_budget_mb"] == 2048
    assert body["origin_device_id"] == machine_id
    assert body["updated_at"]

    listed = client.get("/api/v1/cloudsync/policies", params={"machine_id": machine_id}).json()
    assert len(listed) == 1
    assert listed[0]["asset_kind"] == "stem_bundle"
    assert listed[0]["mode"] == "cached"


def test_put_policy_upsert_overwrites_mode(client: TestClient):
    machine_id = _registered_machine_id(client)
    for mode in ("stream", "pinned"):
        client.put(
            "/api/v1/cloudsync/policies",
            json={
                "machine_id": machine_id,
                "asset_kind": "anlz_cache",
                "mode": mode,
            },
        )
    listed = client.get("/api/v1/cloudsync/policies", params={"machine_id": machine_id}).json()
    assert len(listed) == 1
    assert listed[0]["mode"] == "pinned"


def test_put_policy_unknown_machine_404s(client: TestClient):
    r = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": "does-not-exist",
            "asset_kind": "audio",
            "mode": "pinned",
        },
    )
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "MACHINE_NOT_FOUND"


def test_put_policy_invalid_mode_422s(client: TestClient):
    machine_id = _registered_machine_id(client)
    r = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": "audio",
            "mode": "not-a-mode",
        },
    )
    assert r.status_code == 422


def test_put_policy_invalid_asset_kind_422s(client: TestClient):
    """The AssetKind Literal is the HTTP-level vocabulary gate, before SQLite's CHECK."""
    machine_id = _registered_machine_id(client)
    r = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": "waveform_png",
            "mode": "pinned",
        },
    )
    assert r.status_code == 422


@pytest.mark.parametrize("asset_kind", ("lyrics_cache", "karaoke_words"))
def test_put_policy_accepts_the_v9_asset_kinds(client: TestClient, asset_kind: str):
    """Schema _V10 widened the sync_policies CHECK; the route must accept both new kinds."""
    machine_id = _registered_machine_id(client)
    put = client.put(
        "/api/v1/cloudsync/policies",
        json={
            "machine_id": machine_id,
            "asset_kind": asset_kind,
            "mode": "pinned",
        },
    )
    assert put.status_code == 200, put.text
    assert put.json()["asset_kind"] == asset_kind
    listed = client.get("/api/v1/cloudsync/policies", params={"machine_id": machine_id}).json()
    assert [row["asset_kind"] for row in listed] == [asset_kind]


# ----------------------------------------------------------- playlist pins


def test_put_playlist_pin_round_trips_with_name(client: TestClient):
    machine_id = _registered_machine_id(client)
    put = client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": machine_id,
            "playlist_id": "cs-pl-001",
            "mode": "pinned",
        },
    )
    assert put.status_code == 200
    body = put.json()
    assert body["playlist_name"] == "Gig Crate"
    assert body["mode"] == "pinned"

    listed = client.get("/api/v1/cloudsync/playlist-pins", params={"machine_id": machine_id}).json()
    assert len(listed) == 1
    assert listed[0]["playlist_name"] == "Gig Crate"


def test_put_playlist_pin_unknown_playlist_404s(client: TestClient):
    machine_id = _registered_machine_id(client)
    r = client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": machine_id,
            "playlist_id": "no-such-playlist",
            "mode": "pinned",
        },
    )
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "PLAYLIST_NOT_FOUND"


def test_put_playlist_pin_unknown_machine_404s(client: TestClient):
    r = client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": "does-not-exist",
            "playlist_id": "cs-pl-001",
            "mode": "pinned",
        },
    )
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "MACHINE_NOT_FOUND"


# ----------------------------------------------------------- overview


def test_overview_counts_pinned_and_unhydrated(client: TestClient, state_db_path: Path):
    machine_id = _registered_machine_id(client)
    # The seed rows carry no machine_id. A writable open claims them for this
    # machine (open_rw's post-migration backfill), the way production does,
    # so they count as THIS machine's copies.
    claim = state_db.open_rw(state_db_path)
    try:
        claimed = claim.execute("SELECT COUNT(*) FROM track_locations WHERE machine_id = ?", (machine_id,)).fetchone()[
            0
        ]
    finally:
        claim.close()
    assert claimed == 2
    client.put(
        "/api/v1/cloudsync/playlist-pins",
        json={
            "machine_id": machine_id,
            "playlist_id": "cs-pl-001",
            "mode": "pinned",
        },
    )

    r = client.get("/api/v1/cloudsync/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["total_tracks"] == 3
    assert len(body["machines"]) == 1
    m = body["machines"][0]
    assert m["machine_id"] == machine_id
    assert m["pinned_tracks"] == 3
    assert m["cached_tracks"] == 0
    assert m["stream_tracks"] == 0
    # track-001 is available locally; track-002 (unavailable row) and
    # track-003 (no row) are not.
    assert m["unhydrated_pinned_count"] == 2
    assert m["last_sync_at"] is None


def test_overview_zero_machines_when_none_registered(state_db_path: Path):
    # No GET /machines call yet in this test -- nothing self-registered.
    with _make_client(state_db_path) as c:
        r = c.get("/api/v1/cloudsync/overview")
    assert r.status_code == 200
    body = r.json()
    assert body["total_tracks"] == 3
    assert body["machines"] == []


# ----------------------------------------------------------- unavailable db


def test_missing_db_503s(tmp_path: Path):
    missing = tmp_path / "nope" / "state.db"
    with _make_client(missing) as c:
        r = c.get("/api/v1/cloudsync/machines")
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "CLOUDSYNC_DB_UNAVAILABLE"


@pytest.mark.requirement("PLAYLIST-16619")
def test_playlist_unpin_apply_readback(client: TestClient, state_db_path: Path):
    """[if] HTTP removes a pin [then] readback omits its tombstone, [else stop]."""
    import sqlite3

    machine = _registered_machine_id(client)
    target = {"machine_id": machine, "playlist_id": "cs-pl-001"}
    put = client.put("/api/v1/cloudsync/playlist-pins", json={**target, "mode": "pinned"})
    assert put.status_code == 200
    assert client.get("/api/v1/cloudsync/playlist-pins", params={"machine_id": machine}).json() == [put.json()]
    removed = client.post(
        "/api/v1/cloudsync/policies/apply", json={"changes": {"removed_pins": [target]}, "dry_run": False}
    )
    assert removed.status_code == 200
    assert removed.json()["written"] is True
    assert client.get("/api/v1/cloudsync/playlist-pins", params={"machine_id": machine}).json() == []
    with sqlite3.connect(state_db_path) as conn:
        assert conn.execute("SELECT deleted_at FROM playlist_pins").fetchone()[0]
        assert conn.execute("SELECT COUNT(*) FROM playlist_memberships").fetchone()[0] == 3
