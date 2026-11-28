"""Settings > Analysis prefs reach the own beatgrid producer (#10256).

The prefs are written the way the app writes them (PUT /api/v1/ui-prefs on a
real app over a temp data dir); the producer's model run, decoder probe and
fingerprint are stubbed, and `record_from_payload` is captured, so the test
reads exactly what one analysis job hands on.

-Claude
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.analysis.backends import analysis_prefs, range_hint
from apps.analysis.backends import own_beatgrid as own_beatgrid_module
from apps.analysis.backends.analysis_prefs import (
    AnalysisPrefs,
    bpm_range_bounds,
    global_bpm_range,
    read_analysis_prefs,
)
from apps.analysis.backends.grid_fit_setting import GRID_FIT_ENV
from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.routes import ui_prefs
from apps.webui.server.sqlite_backend import SqliteBackend


def _put_prefs(data_dir: Path, body: dict[str, Any]) -> None:
    state_path = data_dir / "state" / "state.db"
    state_db.open_rw(state_path).close()
    app = create_app(
        backend=SqliteBackend(state_path),
        bind_host="127.0.0.1",
        hostname="test-host",
        mount_frontend=False,
        state_db_path=str(state_path),
    )
    app.state.data_dir = data_dir
    with TestClient(app) as client:
        assert client.put("/api/v1/ui-prefs", json=body).status_code == 200


def _run_producer(monkeypatch: pytest.MonkeyPatch, data_dir: Path, track_range: tuple[float, float] | None) -> dict:
    """One OwnBeatgridBackfillBackend.analyze job with the model stubbed; returns record_from_payload's kwargs."""
    monkeypatch.delenv(GRID_FIT_ENV, raising=False)
    monkeypatch.setattr("apps.shared.paths.DATA_DIR", data_dir)
    monkeypatch.setattr("apps.analysis_beatgrid.weights.resolve_checkpoint", lambda: ("/checkpoint", "ab" * 32))
    monkeypatch.setattr(own_beatgrid_module, "require_resampler", lambda: None)
    monkeypatch.setattr(own_beatgrid_module, "canonical_decode_fingerprint", lambda path: "1f" * 32)
    monkeypatch.setattr(own_beatgrid_module, "run_runner", lambda audio_path, checkpoint, *, device: {})
    monkeypatch.setattr(own_beatgrid_module, "library_genre", lambda stable_id: None)
    monkeypatch.setattr(range_hint, "track_bpm_range", lambda stable_id, db_path=None: track_range)
    seen: dict[str, Any] = {}

    def _capture(payload: dict, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "record"

    monkeypatch.setattr(own_beatgrid_module, "record_from_payload", _capture)
    audio = data_dir / "track.wav"
    audio.write_bytes(b"fixture")
    assert own_beatgrid_module.OwnBeatgridBackfillBackend.analyze(audio, "sid-prefs") == "record"
    return seen


def test_the_python_presets_match_the_route_literals() -> None:
    """[if] the producer and the ui-prefs route list the presets [then] they are the same lists, [else stop]."""
    from typing import get_args

    assert get_args(ui_prefs.AnalysisBpmRangePref) == analysis_prefs.BPM_RANGE_PRESETS
    assert get_args(ui_prefs.AnalysisGridModePref) == analysis_prefs.GRID_MODES


def test_no_prefs_file_reads_the_defaults(tmp_path: Path) -> None:
    """[if] ui-prefs.json does not exist [then] the prefs are 70-180 and auto and no global range applies, [else stop]."""
    prefs = read_analysis_prefs(tmp_path / "state" / "ui-prefs.json")
    assert prefs == AnalysisPrefs(bpm_range="70-180", grid_mode="auto")
    assert global_bpm_range(prefs) is None


def test_a_preset_names_its_bounds() -> None:
    """[if] a BPM range preset is read [then] its bounds are the two numbers it names, [else stop]."""
    assert bpm_range_bounds("85-170") == (85.0, 170.0)
    assert global_bpm_range(AnalysisPrefs(bpm_range="93-186", grid_mode="auto")) == (93.0, 186.0)
    with pytest.raises(ValueError, match="analysis_bpm_range"):
        bpm_range_bounds("60-120")


def test_an_unknown_stored_value_raises_naming_ui_prefs(tmp_path: Path) -> None:
    """[if] ui-prefs.json holds an unknown BPM range [then] reading it raises naming ui-prefs.json, [else stop]."""
    path = tmp_path / "ui-prefs.json"
    path.write_text(json.dumps({"analysis_bpm_range": "60-120"}), encoding="utf-8")
    with pytest.raises(ValueError, match="ui-prefs.json"):
        read_analysis_prefs(path)


def test_a_put_range_reaches_the_next_producer_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] analysis_bpm_range 85-170 is PUT and the track has no range [then] the next job passes (85, 170), [else stop]."""
    data_dir = tmp_path / "data"
    _put_prefs(data_dir, {"analysis_bpm_range": "85-170", "analysis_grid_mode": "fixed"})
    seen = _run_producer(monkeypatch, data_dir, track_range=None)
    assert seen["bpm_range"] == (85.0, 170.0)
    assert seen["grid_fit"] == "line"


def test_a_track_range_still_wins_over_the_global_pref(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the track has its own range and the global pref is 85-170 [then] the job passes the track's range, [else stop]."""
    data_dir = tmp_path / "data"
    _put_prefs(data_dir, {"analysis_bpm_range": "85-170"})
    seen = _run_producer(monkeypatch, data_dir, track_range=(93.0, 186.0))
    assert seen["bpm_range"] == (93.0, 186.0)


def test_default_prefs_leave_the_producer_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no Analysis pref was ever written [then] the job passes no range and the configured fitter, [else stop]."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    seen = _run_producer(monkeypatch, data_dir, track_range=None)
    assert seen["bpm_range"] is None
    assert seen["grid_fit"] == "const_regions"
