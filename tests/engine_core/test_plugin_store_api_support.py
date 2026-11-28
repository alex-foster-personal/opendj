"""Shared helpers for PLUG-6522 plugin store API end-to-end tests."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from apps.engine_core.plugins_api import RUNTIME_STATE_ATTR, StoreConfig, mount_plugins
from apps.plugins.manifest import MANIFEST_FILENAME
from apps.plugins.state import load_state, plugins_dir, save_state
from tests.platform_capabilities import posix_permission_denial_supported
from tests.plugins.plugin_kit import (
    BASE,
    LocalStore,
    data_plugin,
    module_plugin,
    png_bytes,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    symlink_or_skip,
)

core = APIRouter()


@core.get("/api/v1/health")
def _health() -> dict[str, str]:
    return {"ok": "yes"}


@core.get("/api/v1/taken/ping")
def _taken() -> dict[str, str]:
    return {"owner": "core"}


@core.get("/api/v1/taken/{thing_id}")
def _taken_thing(thing_id: str) -> dict[str, str]:
    return {"owner": "core", "thing": thing_id}


def _boot(data: Path, store: LocalStore) -> TestClient:
    app = FastAPI()
    app.include_router(core)
    mount_plugins(app, data, config=StoreConfig(fetch=store.fetch, base_url=BASE, trusted=store.trusted))
    return TestClient(app)


def _shown_build(client: TestClient, plugin_id: str) -> str:
    """The archive digest the store page shows for ``plugin_id``, as an install sends back."""
    rows = client.get("/api/v1/plugins").json()["plugins"]
    return next((r["available_sha256"] for r in rows if r["plugin_id"] == plugin_id), None) or ""


def _install(client: TestClient, plugin_id: str = "opendj.test-mod", **extra):
    body = {
        "channel": "stable",
        "accept_permissions": ["net:lan"],
        "archive_sha256": _shown_build(client, plugin_id),
        **extra,
    }
    return client.post(f"/api/v1/plugins/{plugin_id}/install", json=body)


def _sideload(client: TestClient, body: dict):
    """Sideload with consent bound to the source's manifest as it stands now, as a preview would give."""
    digest = hashlib.sha256((Path(body["path"]) / MANIFEST_FILENAME).read_bytes()).hexdigest()
    return client.post("/api/v1/plugins/sideload", json={"manifest_sha256": digest, **body})


_UI_STREAM_CAPPED = """
import resource, sys
from pathlib import Path
from fastapi import HTTPException
from apps.engine_core.plugins_api import _chunks, _verified_handle
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails
try:
    handle = _verified_handle(Path(sys.argv[1]), "ui/big.js", sys.argv[2])
except HTTPException as exc:
    print(exc.status_code)
else:
    print(sum(len(chunk) for chunk in _chunks(handle)))
"""


def _installed(tmp_path: Path, plugin_id: str = "opendj.test-mod") -> Path:
    return plugins_dir(tmp_path) / plugin_id / "1.0.0"
