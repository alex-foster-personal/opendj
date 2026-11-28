"""requirement: SKIN-10494 (Denon DJ SC LIVE 4 practice replica, epic #9366, ADR-0137)

[if] panel.json or panel.reference.json drifts from build_sc_live_4_panel.py output [then] the pair is hand-edited, [else stop].
[if] the shipped pair fails control_position_error (PASS, p95 <= 8 px, max <= 15 px) [then] the replica is misplaced, [else stop].
[if] the reference is not a measurement (measured true, px per control, calibration, sha256, repeat pass) [then] UNKNOWN was bypassed, [else stop].
[if] a reference px box does not convert to its recorded mm within tolerance [then] the trace is inconsistent, [else stop].
[if] a 20 mm move of d1-play-pause still passes control_position_error [then] the gate is blind, [else stop].
[if] panel.json breaks a left-right or above-below neighbour order from the reference [then] controls swapped, [else stop].
[if] a control lies outside the 719 x 404 mm panel or an id repeats [then] the layout is invalid, [else stop].
[if] the files fail the panel layout or reference JSON Schema [then] the format drifted, [else stop].
[if] any wire is not a channel-16 placeholder, or two controls share one, or shift_midi is set [then] a wire was invented, [else stop].
[if] contrast_check fails the SC LIVE 4 practice skin manifest [then] the skin is unreadable, [else stop].
[if] GET /api/v1/practice/devices does not list sc-live-4 or serves other than 128 controls [then] the route is broken, [else stop].
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_sc_live_4_panel.py"
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "sc-live-4"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-sc-live-4" / "skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
CONTROL_COUNT = 128
PLACEHOLDER_CH = 16


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_sc_live_4_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


# ----------------------------------------------------------------- builder drift


def test_panel_pair_matches_builder() -> None:
    """[if] the shipped pair differs from the builder's output [then] it was hand-edited, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


# ----------------------------------------------------------------- position error


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] the checker CLI does not exit 0 with [PASS] on the shipped pair [then] positions fail, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    """[if] p95 > 8 px, max > 15 px, or max == 0 (a copied pair) [then] the measurement is not real, [else stop]."""
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] the reference lacks measured true, a px box per control, sha256s or calibration [then] UNKNOWN was bypassed, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_pdf_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert trace["repeat_spread_mm"] > 0
    assert len(trace["repeat_pass"]) >= 3
    assert trace["mm_per_px"]["x"] > 0 and trace["mm_per_px"]["y"] > 0
    ids = {c["id"] for c in ref["controls"]}
    assert set(trace["manual_ids"]) <= ids and len(trace["manual_ids"]) < len(ids) // 4
    for b in ref["controls"]:
        assert b["px"] is not None
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]


def test_calibration_is_isotropic_within_half_percent() -> None:
    """[if] the x and y mm-per-px scales differ by more than 0.5 percent [then] the footprint was misread, [else stop]."""
    scale = _reference()["trace"]["mm_per_px"]
    assert abs(scale["x"] - scale["y"]) / scale["x"] < 0.005


def test_repeat_pass_is_within_recorded_spread() -> None:
    """[if] a second read of a control differs from the first by more than repeat_spread_mm [then] the spread is understated, [else stop]."""
    ref = _reference()
    trace = ref["trace"]
    by_id = {c["id"]: c for c in ref["controls"]}
    for cid, px in trace["repeat_pass"].items():
        x, y, w, h = _mm_from_px_row(px, trace)
        first = by_id[cid]
        dx = (x + w / 2) - (first["x"] + first["w"] / 2)
        dy = (y + h / 2) - (first["y"] + first["h"] / 2)
        assert abs(dx) <= trace["repeat_spread_mm"] + 1e-6, cid
        assert abs(dy) <= trace["repeat_spread_mm"] + 1e-6, cid


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    """[if] d1-play-pause moved 20 mm still passes [then] the checker is blind, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out
    assert control_position_error.measure(cand, _reference()).worst[0][0] == "d1-play-pause"


def test_relative_order_matches_reference() -> None:
    """[if] any left-right or above-below neighbour pair of the reference is inverted in panel.json [then] controls swapped, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-loop-in", "d1-loop-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch3-level", "ch1-level") in lr  # physical strip order 3 1 2 4
    assert ("d1-jog", "d2-jog") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-in" in v and "d1-loop-out" in v for v in _order_violations(swapped, (lr, ab)))


# ----------------------------------------------------------------- layout file


def test_layout_geometry_and_ids() -> None:
    """[if] an id repeats, a rectangle leaves the 719 x 404 mm panel, or measured is set [then] the layout is invalid, [else stop]."""
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (719.0, 404.0)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "SC_LIVE_4_MAP"
    assert "measured" not in doc


def test_wires_are_unique_placeholders_never_transcriptions() -> None:
    """[if] a wire leaves channel 16, repeats, or carries a shift row [then] a wire was invented, [else stop]."""
    doc = _panel()
    seen: set[tuple[int, str, int]] = set()
    for c in doc["controls"]:
        wire = c["midi"]
        assert wire["ch"] == PLACEHOLDER_CH, c["id"]
        assert c["shift_midi"] is None, c["id"]
        key = (wire["ch"], wire["kind"], wire["id"])
        assert key not in seen, c["id"]
        seen.add(key)
    assert "PLACEHOLDER" in doc["sources"]["wire"]


def test_files_validate_against_schemas() -> None:
    """[if] either file fails its JSON Schema [then] the format drifted, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())


# ----------------------------------------------------------------- contrast


def test_shipped_sc_live_4_skin_meets_aa() -> None:
    """[if] any contrast pair of the skin manifest misses WCAG AA [then] the skin is unreadable, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


# ----------------------------------------------------------------- route


def test_route_lists_and_serves_sc_live_4(client: TestClient) -> None:
    """[if] the practice route omits sc-live-4 or serves other than 128 controls [then] the route is broken, [else stop]."""
    assert "sc-live-4" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/sc-live-4")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
