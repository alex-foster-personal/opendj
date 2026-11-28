"""Per-lane analyze-on-import auto-drain (#10259)."""

from __future__ import annotations

import pytest

from apps.webui.server.auto_analyze_prefs import lanes_from_prefs
from apps.webui.server.routes import ingest as ingest_mod
from apps.webui.server.routes import ui_prefs
from tests.webui.analysis.conftest import _audio, _enable_all_steps, _seed, _wait, _watcher

_ANALYZER_ON = {
    "auto_analyze_grid": True,
    "auto_analyze_key": True,
    "auto_analyze_sections": True,
    "auto_analyze_vocals": False,
}


@pytest.mark.requirement("ANALYSIS-11724")
def test_queue_reports_auto_lanes_defaults_and_after_put(client, app, tmp_path):
    """[if] GET /analysis-queue is called [then] auto.lanes reflects ui-prefs, [else stop]."""
    out = client.get("/api/v1/analysis-queue").json()
    assert out["auto"]["lanes"] == {
        "grid": True,
        "key": True,
        "sections": True,
        "vocals": False,
    }
    client.put("/api/v1/ui-prefs", json={"auto_analyze_vocals": True})
    out2 = client.get("/api/v1/analysis-queue").json()
    assert out2["auto"]["lanes"]["vocals"] is True


@pytest.mark.requirement("ANALYSIS-11724")
def test_tick_starts_with_vocals_lane_off(app, client, tmp_path):
    """[if] vocals is off and work pends [then] the tick starts a drain, [else stop]."""
    _seed(app, "lane0001", _audio(tmp_path, "lane.mp3"))
    _enable_all_steps(client)
    assert client.put("/api/v1/ui-prefs", json=_ANALYZER_ON).status_code == 200
    with ingest_mod._job_lock:
        ingest_mod._JOBS.current = None
    app.state.auto_analyze.last_signature = None
    watcher = _watcher(app)
    assert watcher.tick() == "started"
    _wait(client, timeout_s=30)


@pytest.mark.requirement("ANALYSIS-11724")
def test_turning_vocals_on_rearms_over_the_same_track(app, client, tmp_path):
    """[if] vocals is turned on over the same pending track [then] the signature moves, [else stop]."""
    _seed(app, "rear0001", _audio(tmp_path, "rear.mp3"))
    _enable_all_steps(client)
    client.put("/api/v1/ui-prefs", json=_ANALYZER_ON)
    lanes_off = ui_prefs.read_auto_analyze_lanes(app)
    sig_before = ingest_mod.unmapped_backlog(lanes=lanes_off).signature
    client.put("/api/v1/ui-prefs", json={"auto_analyze_vocals": True})
    lanes_on = ui_prefs.read_auto_analyze_lanes(app)
    sig_after = ingest_mod.unmapped_backlog(lanes=lanes_on).signature
    assert sig_before != sig_after
    with ingest_mod._job_lock:
        ingest_mod._JOBS.current = None
    app.state.auto_analyze.last_signature = sig_before
    watcher = _watcher(app)
    assert watcher.tick() == "started"


@pytest.mark.requirement("ANALYSIS-11724")
def test_manual_vocals_order_ignores_auto_analyze_vocals_off(app, client, tmp_path):
    """[if] auto_analyze_vocals is off [then] a manual vocals order still queues, [else stop]."""
    sid = "manu0001"
    _seed(app, sid, _audio(tmp_path, "manual.mp3"))
    _enable_all_steps(client)
    client.put("/api/v1/ui-prefs", json=_ANALYZER_ON)
    r = client.post(f"/api/v1/analysis-queue/orders/{sid}/vocals")
    assert r.status_code == 202
    body = r.json()
    assert body["kind"] == "vocals"
    job = ingest_mod._JOBS.current
    assert job is not None and job.scope == "track" and job.steps == ["vocals"]


@pytest.mark.requirement("ANALYSIS-11724")
def test_run_with_every_lane_off_is_422(client):
    """[if] every analyze lane is off [then] POST /analysis-queue/run is 422, [else stop]."""
    prefs = lanes_from_prefs(
        {
            "auto_analyze_grid": False,
            "auto_analyze_key": False,
            "auto_analyze_sections": False,
            "auto_analyze_vocals": False,
        }
    )
    assert not prefs
    r = client.put(
        "/api/v1/ui-prefs",
        json={
            "auto_analyze_grid": False,
            "auto_analyze_key": False,
            "auto_analyze_sections": False,
            "auto_analyze_vocals": False,
        },
    )
    assert r.status_code == 200
    run = client.post("/api/v1/analysis-queue/run")
    assert run.status_code == 422
    assert "Settings" in run.text and "Analysis" in run.text
