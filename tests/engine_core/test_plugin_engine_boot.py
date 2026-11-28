"""PLUG-6522e: the REAL engine loads an enabled module at boot, runs its hooks,
and still answers health. Subprocess, because ``create_app`` resolves paths
from ``MDT_DATA_DIR`` at import time (see tests/engine_core/test_health_route_async.py).

[if] an enabled module is installed [then] the real engine serves its route and still answers health, [else stop].
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.plugins.plugin_kit import (
    module_plugin,
    restore_apps_path,  # noqa: F401  (autouse fixture)
)

pytestmark = pytest.mark.requirement("PLUG-6522e")

REPO_ROOT = Path(__file__).resolve().parents[2]

#: First engine start: preview and sideload the plugin source through the real
#: store routes, as the store page does, so its files and record are the installer's own.
_INSTALL = """
import json, os, sys
from pathlib import Path
from starlette.testclient import TestClient
from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig

app = create_app(EngineConfig(data_dir=Path(os.environ["MDT_DATA_DIR"])))
with TestClient(app, base_url="http://127.0.0.1") as client:
    preview = client.post("/api/v1/plugins/sideload/preview", json={"path": sys.argv[1]}).json()
    done = client.post("/api/v1/plugins/sideload", json={
        "path": sys.argv[1], "accept_permissions": preview["permissions"],
        "manifest_sha256": preview["manifest_sha256"]})
print(json.dumps({"status": done.status_code, "body": done.json()}))
"""

#: Second engine start: the restart that loads what the first one installed.
_PROBE = """
import json, os
from pathlib import Path
from starlette.testclient import TestClient
from apps.engine_core.app import HEALTH_PATH, create_app
from apps.engine_core.config import EngineConfig

app = create_app(EngineConfig(data_dir=Path(os.environ["MDT_DATA_DIR"])))
with TestClient(app, base_url="http://127.0.0.1") as client:
    import apps.plugtest_mod.plugin as plugin
    started = list(plugin.STARTED)
    out = {
        "health": client.get(HEALTH_PATH).status_code,
        "ping": client.get("/api/v1/plugtest/ping").json(),
        "rows": client.get("/api/v1/plugins").json()["plugins"],
        "slots": client.get("/api/v1/plugins/ui-slots").json(),
        "started": started,
    }
print(json.dumps(out))
"""


def _engine(script: str, data_dir: Path, *args: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", script, *args],
        cwd=REPO_ROOT,
        env={**os.environ, "MDT_DATA_DIR": str(data_dir), "MDT_PLUGIN_DEV": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_the_engine_boots_an_enabled_module(tmp_path: Path) -> None:
    data_dir = tmp_path / "engine-data"
    src = module_plugin().write_dir(tmp_path / "src")
    installed = _engine(_INSTALL, data_dir, str(src))
    assert installed["status"] == 200, installed["body"]
    assert installed["body"]["restart_required"] is True  # it loads at the next start, never mid-session

    out = _engine(_PROBE, data_dir)
    assert out["health"] == 200
    assert out["ping"] == {"pong": "opendj.test-mod"}
    assert out["started"] == ["opendj.test-mod"]
    assert [(r["plugin_id"], r["load_status"]) for r in out["rows"]] == [("opendj.test-mod", "loaded")]
    assert [s["slot"] for s in out["slots"]] == ["topbar.end"]
