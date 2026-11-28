"""Shared helpers for the CloudSync operator route tests."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.sync_hub import client
from apps.webui.server.app import create_app
from apps.webui.server.share_gate import ShareConfig
from apps.webui.server.sqlite_backend import SqliteBackend
from tests.cloudsync.conftest import ENROLL_OWNER_EMAIL
from tests.cloudsync.test_hub_sync import _open

LOOPBACK_CLIENT: tuple[str, int] = ("127.0.0.1", 50123)
#: What a browser on the machine sends as Host; TestClient's default
#: ``testserver`` is not a loopback authority and the guard refuses it.
LOOPBACK_BASE_URL: str = "http://127.0.0.1:8686"


@contextmanager
def ops_client(
    data_dir: Path,
    *,
    client_addr: tuple[str, int] = LOOPBACK_CLIENT,
    share_config: ShareConfig | None = None,
) -> Iterator[TestClient]:
    """The real webui app over ``data_dir``'s state DB, called from ``client_addr``
    with a loopback ``Host``."""
    db_path = client.state_db_path(data_dir)
    state_db.open_rw(db_path, apply_schema=True).close()
    app = create_app(
        backend=SqliteBackend(db_path),
        bind_host="127.0.0.1",
        hostname="cloudsync-ops-test",
        state_db_path=str(db_path),
        mount_frontend=False,
        port=8686,
        frontend_port=5173,
        share_config=share_config,
    )
    with TestClient(app, base_url=LOOPBACK_BASE_URL, client=client_addr) as http:
        yield http


def _hub_track_title(hub_dir: Path, stable_id: str) -> str | None:
    conn = _open(hub_dir)
    try:
        row = conn.execute("SELECT title FROM tracks WHERE stable_id = ?", (stable_id,)).fetchone()
        return None if row is None else str(row[0])
    finally:
        conn.close()


def _mint_over_http(hub_dir: Path, email: str = ENROLL_OWNER_EMAIL) -> Any:
    with ops_client(hub_dir) as http:
        return http.post("/api/v1/cloudsync/enrollment-grants", json={"owner_email": email})
