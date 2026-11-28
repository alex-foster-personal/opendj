"""requirement: SKIN-10480, SKIN-8871A, SKIN-8871C, SKIN-8871D (DDJ-SX3 replica, epic #9366)

if the shipped DDJ-SX3 panel and measured reference fail control_position_error thresholds then broken
if the DDJ-SX3 reference is not a measurement (measured true, px box per control, calibration) then broken
if DDJ-SX3 reference px boxes do not convert to the recorded mm within tolerance then broken
if a 20 mm shift of d1-play-pause still passes control_position_error against the DDJ-SX3 reference then broken
if the DDJ-SX3 panel breaks left-right or above-below order from its reference then broken
if deck 2 is not a translation of deck 1 (same relative layout, no mirror) then broken
if panel.json drifts from build_sx3_panel.py output then broken
if the DDJ-SX3 panel or reference fails its JSON schema, has a duplicate id or a rectangle outside the panel then broken
if contrast_check fails the shipped DDJ-SX3 practice skin then broken
if GET /api/v1/practice/devices does not list ddj-sx3, or /devices/ddj-sx3 does not serve every control then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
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
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-sx3"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_sx3_panel.py"
SCHEMA = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / "practice-ddj-sx3" / "skin.json"


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_sx3_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _centres(doc: dict) -> dict[str, tuple[float, float]]:
    return {c["id"]: (c["x"] + c["w"] / 2, c["y"] + c["h"] / 2) for c in doc["controls"]}


# ----------------------------------------------------------------- position error


def test_shipped_measured_pair_passes(capsys) -> None:  # type: ignore[no-untyped-def]
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_pair_thresholds_nonzero() -> None:
    doc, ref = _panel(), _reference()
    report = control_position_error.measure(doc, ref)
    assert report.verdict == "PASS", report
    assert report.matched == len(doc["controls"]) == len(ref["controls"])
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0  # normalised layout vs raw trace: a copy-paste pair cannot pass here


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    assert trace["repeat_spread_mm"] > 0
    px = trace["panel_px"]
    # x and y scales are computed independently from the plate; both must reproduce the panel size.
    assert abs((px["x1"] - px["x0"] + 1) * trace["mm_per_px"]["x"] - panel_doc["panel"]["w"]) < 0.05
    assert abs((px["y1"] - px["y0"] + 1) * trace["mm_per_px"]["y"] - panel_doc["panel"]["d"]) < 0.05
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    for b in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06 and abs(b["y"] - y_mm) <= 0.06
        assert abs(b["w"] - w_mm) <= 0.06 and abs(b["h"] - h_mm) <= 0.06


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    assert "d1-play-pause" in capsys.readouterr().out
    assert control_position_error.measure(cand, _reference()).worst[0][0] == "d1-play-pause"


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 200
    assert ("d1-loop-in", "d1-loop-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-in" in v for v in _order_violations(swapped, (lr, ab)))


def test_deck_2_is_a_translation_of_deck_1() -> None:
    cen = _centres(_panel())
    pairs = [(k, "d2-" + k[3:]) for k in cen if k.startswith("d1-") and k not in ("d1-deck-1", "d1-deck-3")]
    assert len(pairs) >= 30
    dx = [cen[b][0] - cen[a][0] for a, b in pairs]
    dy = [cen[b][1] - cen[a][1] for a, b in pairs]
    assert max(dx) - min(dx) <= 2.0, (min(dx), max(dx))  # one offset for the whole deck, not a mirror
    assert max(abs(v) for v in dy) <= 2.0
    assert 430 <= sum(dx) / len(dx) <= 440  # measured 764..765 px at 0.569 mm/px


# ----------------------------------------------------------------- layout files


def test_panel_json_matches_builder() -> None:
    assert json.loads(json.dumps(_load_builder().build())) == _panel()


@pytest.mark.parametrize(
    ("doc", "schema"),
    [(PANEL, SCHEMA / "panel-layout.schema.json"), (REFERENCE, SCHEMA / "panel-reference.schema.json")],
)
def test_files_validate(doc: Path, schema: Path) -> None:
    jsonschema.validate(json.loads(doc.read_text()), json.loads(schema.read_text()))


def test_ids_unique_and_inside_panel() -> None:
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids))
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0 and c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]


def test_shipped_sx3_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


# ----------------------------------------------------------------- route


def test_route_lists_and_serves_sx3() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "ddj-sx3" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/ddj-sx3")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == len(_panel()["controls"])
