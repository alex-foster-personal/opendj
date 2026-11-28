"""PLUG-12089 / #12403: provider-free core evidence through the real engine.

Synthesized track and analysis INPUTS exercise SQLite FTS and analysis projections.
The performance server reports no browser open; this does not test decoded audio.
Child processes isolate legacy import-time paths and exercise lifespan shutdown.

[if] providers are absent or disabled [then] real core routes work after boot, [else stop].
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.plugins.plugin_kit import provider_plugin

pytestmark = pytest.mark.requirement("PLUG-12089")

REPO_ROOT = Path(__file__).resolve().parents[2]

_BOOT = """
import json
import os
import sys
from pathlib import Path
from starlette.testclient import TestClient
from apps.engine_core.app import create_app
from apps.engine_core.config import EngineConfig
from apps.plugins.state import load_state, plugins_dir

cfg = EngineConfig(data_dir=Path(os.environ["MDT_DATA_DIR"]))
app = create_app(cfg)
"""

_INSTALL_AND_DISABLE = (
    _BOOT
    + """
with TestClient(app, base_url="http://127.0.0.1") as client:
    preview = client.post("/api/v1/plugins/sideload/preview", json={"path": sys.argv[1]})
    assert preview.status_code == 200, preview.text
    consent = preview.json()
    installed = client.post("/api/v1/plugins/sideload", json={
        "path": sys.argv[1], "accept_permissions": consent["permissions"],
        "manifest_sha256": consent["manifest_sha256"],
    })
    assert installed.status_code == 200, installed.text
    assert installed.json()["enabled"] is True, installed.text
    assert installed.json()["restart_required"] is True, installed.text
    disabled = client.post("/api/v1/plugins/opendj.test-provider/disable")
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False, disabled.text
    state = load_state(plugins_dir(cfg.data_dir))
    record = state.plugins["opendj.test-provider"]
    assert record.enabled is False
    assert record.source == "sideload"
print(json.dumps({"installed": installed.json(), "disabled": disabled.json()}))
"""
)

_PROBE = (
    _BOOT
    + """
from datetime import UTC, datetime
from apps.analysis.record import AnalysisRecord
from apps.analysis.store import upsert_record
from apps.shared.state import db as state_db
from apps.shared.state.writer import StateWriter

# Synthesized inputs: 60 seconds at 120 BPM, bars every 2 seconds.
# Each onset is exactly on a downbeat and in a different cue bin.
sid = "provider-free-synthesized-track"
title = "Providerfreeprobe Synthesized Track"
onsets = [0.0, 8.0, 16.0, 24.0, 32.0, 40.0, 48.0, 56.0]
conn = state_db.open_rw(cfg.state_db)
try:
    with StateWriter(conn, actor="test") as writer:
        writer.upsert_track(
            stable_id=sid, stable_id_tier="inferred", title=title,
            artists=["Synthesized Artist"], album=None, isrc=None,
            duration_ms=60000, file_path=str(cfg.data_dir / "synthesized-track.wav"),
        )
finally:
    conn.close()
upsert_record(AnalysisRecord(
    stable_id=sid, backend="librosa+madmom", backend_version="test-1.0",
    analyzed_at=datetime(2026, 11, 11, tzinfo=UTC), duration_s=60.0,
    sample_rate=44100, bpm=120.0, bpm_confidence=0.9,
    key_camelot="8A", key_openkey="8m", key_confidence=0.9, energy=6,
    onsets_s=onsets, downbeats_s=[float(t) for t in range(0, 60, 2)],
    features_blob={"rms": [0.5] * 440, "rms_hop": 512},
), db_path=cfg.state_db)

with TestClient(app, base_url="http://127.0.0.1") as client:
    state = load_state(plugins_dir(cfg.data_dir))
    runtime = app.state.plugins
    assert not runtime.hosts, runtime.outcomes
    assert not runtime.manifests, runtime.outcomes
    assert not any(name.startswith("apps.plugtest_provider") for name in sys.modules)
    if sys.argv[1] == "disabled":
        assert set(state.plugins) == {"opendj.test-provider"}
        record = state.plugins["opendj.test-provider"]
        assert record.enabled is False
        assert record.source == "sideload"
        manifest = plugins_dir(cfg.data_dir) / record.plugin_id / record.version / "opendj-plugin.json"
        assert manifest.is_file(), manifest
        assert json.loads(manifest.read_text(encoding="utf-8"))["provider"]["capability_kind"] == "API"
        assert not runtime.loaded(record.plugin_id)
    else:
        assert not state.plugins, state.plugins

    health = client.get("/api/v1/health")
    assert health.status_code == 200, health.text
    assert health.json()["status"] == "ok", health.text
    for field in ("boot_id", "engine_version", "contract_rev"):
        assert health.json()[field], health.text
    assert health.json()["state_db"]["tracks"] == 1, health.text

    search = client.get("/api/v1/search", params={"q": "providerfreeprobe"})
    assert search.status_code == 200, search.text
    assert search.json()["total"] == 1, search.text
    hit, = search.json()["items"]
    assert hit["stable_id"] == sid, hit
    assert hit["title"] == title, hit
    assert hit["artist"] == "Synthesized Artist", hit
    assert hit["duration_ms"] == 60000, hit
    assert "providerfreeprobe" in hit["match_context"].lower(), hit
    assert {"etag", "file_exists", "is_streaming", "vocals", "stems"} <= hit.keys(), hit

    cues = client.get(f"/api/v1/tracks/{sid}/auto-cues")
    assert cues.status_code == 200, cues.text
    assert cues.json()["proposal"] is True, cues.text
    assert cues.json()["stable_id"] == sid, cues.text
    assert cues.json()["backend"] == "librosa+madmom", cues.text
    assert cues.json()["backend_version"] == "test-1.0", cues.text
    assert cues.json()["source"] == "apps.analysis.auto_cues", cues.text
    proposals = cues.json()["proposals"]
    assert [cue["time_s"] for cue in proposals] == onsets, proposals
    assert proposals[0]["kind"] == "intro", proposals
    assert proposals[-1]["kind"] == "outro", proposals
    assert all(cue["source"] == "apps.analysis.auto_cues" for cue in proposals), proposals
    assert all(0 < cue["confidence"] <= 1 for cue in proposals), proposals

    grid = client.get(f"/api/v1/tracks/{sid}/beatgrid-fallback")
    assert grid.status_code == 200, grid.text
    assert grid.json()["stable_id"] == sid, grid.text
    assert grid.json()["backend"] == "librosa+madmom", grid.text
    assert grid.json()["backend_version"] == "test-1.0", grid.text
    assert grid.json()["bpm"] == 120.0, grid.text
    assert grid.json()["source"] == "apps.analysis", grid.text
    assert grid.json()["anlz_available"] is False, grid.text
    beats = grid.json()["beatgrid"]["beats"]
    assert grid.json()["beatgrid"]["source"] == "own", grid.text
    assert grid.json()["beatgrid"]["status"] == "ok", grid.text
    assert grid.json()["beatgrid"]["beat_count"] == len(beats) == 120, grid.text
    assert [beat["t"] for beat in beats] == [i * 0.5 for i in range(120)], beats
    assert [beat["n"] for beat in beats] == [i % 4 + 1 for i in range(120)], beats
    assert all(beat["bpm"] == 120.0 for beat in beats), beats

    lease = client.get("/api/v1/state/ui-mirror/lease")
    assert lease.status_code == 200, lease.text
    assert lease.json()["held"] is False, lease.text
    assert lease.json()["holder"] is None, lease.text
    assert lease.json()["ttl_ms"] > 0, lease.text
    mirror = client.get("/api/v1/state/ui-mirror")
    assert mirror.status_code == 409, mirror.text
    assert mirror.json() == {"client_open": False}, mirror.text

# Output is emitted only AFTER the actual lifespan has shut down successfully.
print(json.dumps({"health": health.json(), "search": search.json(),
    "cues": cues.json(), "grid": grid.json(), "lease": lease.json(), "mirror": mirror.json()}))
"""
)


def _engine(script: str, data_dir: Path, *args: str) -> dict[str, Any]:
    env = {
        **os.environ,
        "MDT_DATA_DIR": str(data_dir),
        "MDT_PLUGIN_DEV": "1",
        "MDT_LIBRARY_MODE": "local",
        "MUSIC_DJ_STATE_BACKEND": "sqlite",
        # Keep unrelated background producers off in this disposable engine.
        "ODJ_AUDIO_ENGINE": "off",
        "MUSIC_DJ_AUTO_ANALYZE": "off",
        "MUSIC_DJ_LIBRARY_JOBS": "off",
        "MUSIC_DJ_COVERAGE_DRAIN": "off",
        "MUSIC_DJ_AHEAD_ANALYSIS": "off",
        "MUSIC_DJ_GRID_PHASE_PRECOMPUTE": "off",
        "MUSIC_DJ_SAMPLER_PRERENDER": "off",
        "MDT_CLOUDSYNC_SCHEDULER": "0",
    }
    env.pop("OPENDJ_TEST_PROVIDER_KEY", None)
    result = subprocess.run(
        [sys.executable, "-c", script, *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (
        f"engine exited {result.returncode}\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("scenario", ["absent", "disabled"])
def test_provider_free_core_routes_after_engine_restart(tmp_path: Path, scenario: str) -> None:
    """[if] providers are absent or persisted disabled [then] core routes work, [else stop]."""
    data_dir = tmp_path / "engine-data"
    if scenario == "disabled":
        source = provider_plugin().write_dir(tmp_path / "provider-source")
        _engine(_INSTALL_AND_DISABLE, data_dir, str(source))
    evidence = _engine(_PROBE, data_dir, scenario)
    assert set(evidence) == {"health", "search", "cues", "grid", "lease", "mirror"}
