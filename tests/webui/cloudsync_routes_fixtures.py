"""Shared fixtures and helpers for CloudSync config router tests (LANE config-ui).

Imported by ``test_cloudsync_routes.py``, ``test_cloudsync_routes_changelog.py``,
and re-exported from ``test_cloudsync_routes`` for ``test_cloudsync_sync_health_route``.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.sync_hub import client as sync_client
from apps.webui.server.app import create_app
from apps.webui.server.sqlite_backend import SqliteBackend

_BASE = datetime(2026, 8, 1, 12, 0, 0, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _insert_track(conn: sqlite3.Connection, stable_id: str, title: str) -> None:
    now = _iso(_BASE)
    content_hash = hashlib.sha256(stable_id.encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO tracks (stable_id, stable_id_tier, title, artists_json, "
        "album, isrc, duration_ms, file_path, content_hash, created_at, "
        "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (stable_id, "inferred", title, json.dumps(["Test Artist"]), None, None, 300000, None, content_hash, now, now),
    )


def _insert_playlist(
    conn: sqlite3.Connection,
    playlist_id: str,
    name: str,
    stable_ids: list[str],
) -> None:
    now = _iso(_BASE)
    conn.execute(
        "INSERT INTO playlists (playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        (playlist_id, name, "rekordbox", playlist_id, now, now),
    )
    for i, sid in enumerate(stable_ids):
        conn.execute(
            "INSERT INTO playlist_memberships (playlist_id, stable_id, position) VALUES (?,?,?)",
            (playlist_id, sid, i),
        )


def _insert_track_location(
    conn: sqlite3.Connection,
    stable_id: str,
    *,
    available: bool,
) -> None:
    now = _iso(_BASE)
    conn.execute(
        "INSERT INTO track_locations (stable_id, kind, file_path, available, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?)",
        (stable_id, "local", f"/tmp/{stable_id}.flac", 1 if available else 0, now, now),
    )


def _seed_state_db(path: Path) -> None:
    """Real v6 schema + 3 tracks + 1 playlist + mixed hydration state."""
    conn = state_db.open_rw(path, apply_schema=True)
    try:
        _insert_track(conn, "cs-track-001", "Midnight Drive")
        _insert_track(conn, "cs-track-002", "Oxide")
        _insert_track(conn, "cs-track-003", "Gulf")
        _insert_playlist(
            conn,
            "cs-pl-001",
            "Gig Crate",
            ["cs-track-001", "cs-track-002", "cs-track-003"],
        )
        # track-001: hydrated local copy. track-002: local row but NOT
        # available (e.g. probed and missing). track-003: no location row
        # at all. Both 002 and 003 should count as unhydrated-when-pinned.
        _insert_track_location(conn, "cs-track-001", available=True)
        _insert_track_location(conn, "cs-track-002", available=False)
    finally:
        conn.close()


def _make_client(db_path: Path) -> TestClient:
    """A webui app serving ``db_path``.

    No ``app.state.data_dir``: since round 3 the cloudsync router takes its
    machine identity from the CONNECTION (``<data-dir>/state/state.db``), so
    setting a second data dir here would describe a configuration that cannot
    exist -- one host, two ``machine_id`` values, and ``machines.name`` is
    UNIQUE.
    """
    app = create_app(
        backend=SqliteBackend(db_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        state_db_path=str(db_path),
        mount_frontend=False,
    )
    return TestClient(app)


def _registered_machine_id(client: TestClient) -> str:
    return client.get("/api/v1/cloudsync/machines").json()[0]["machine_id"]


class _HubTransport:
    """A :class:`apps.sync_hub.client.HubTransport` backed by ``TestClient``.

    Not a mock of the hub: it drives the real router through the real ASGI
    stack. It exists only because ``TestClient`` is not a URL.
    """

    def __init__(self, http: TestClient) -> None:
        self._http = http

    def _decoded(self, response: Any, label: str) -> dict[str, Any]:
        if response.status_code >= 400:
            raise sync_client.SyncTransportError(f"{label} -> HTTP {response.status_code}: {response.text}")
        return dict(response.json())

    def post(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._decoded(self._http.post(path, json=dict(payload)), f"POST {path}")

    def get(self, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        return self._decoded(self._http.get(path, params=dict(params)), f"GET {path}")


def _spoke_data_dir(state_db_path: Path) -> Path:
    """``<data-dir>/state/state.db`` is the layout; the data dir is two up."""
    return state_db_path.parent.parent


def _hub_rows(tmp_path: Path, sql: str) -> list[tuple[Any, ...]]:
    from apps.sync_hub import client as sync_client

    conn = sqlite3.connect(str(sync_client.state_db_path(tmp_path / "hub")))
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _changelog_entries(db_path: Path, table: str) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            "SELECT row_pk, updated_at, origin_device_id FROM local_changelog WHERE table_name = ? ORDER BY seq",
            (table,),
        ).fetchall()
    finally:
        conn.close()
