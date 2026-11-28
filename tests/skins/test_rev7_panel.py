"""requirement: SKIN-10479

if the shipped DDJ-REV7 panel and measured reference fail control_position_error thresholds then broken
if the REV7 reference is not a measurement (measured true, px per row, px converting to the recorded mm) then broken
if a 20 mm shift of d1-start-stop still passes control_position_error then broken
if the REV7 panel breaks left-right or above-below order from the reference then broken
if ddj-rev7 panel.json drifts from build_rev7_panel.py output then broken
if the REV7 panel or reference fails its JSON Schema, or a rectangle leaves the panel then broken
if a REV7 panel wire (base or SHIFT) is neither bound nor hinted by the exported DDJ-REV7 map then broken
if the practice route does not list ddj-rev7 or serve all its controls then broken
if contrast_check fails the REV7 practice skin manifest then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import jsonschema
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-rev7"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_rev7_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-ddj-rev7" / "skin.json"


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_rev7_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ----------------------------------------------------------------- position


def test_shipped_measured_pair_passes(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    doc, ref = _panel(), _reference()
    report = control_position_error.measure(doc, ref)
    assert report.verdict == "PASS", report
    assert report.matched == len(doc["controls"]) == 123
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    trace = ref["trace"]
    assert trace["source_pdf_sha256"].startswith("22b9306a")
    assert trace["repeat_spread_mm"] > 0
    assert sorted(c["id"] for c in ref["controls"]) == sorted(c["id"] for c in panel_doc["controls"])
    for b in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]


def test_negative_control_moved_start_stop_fails(tmp_path: Path, capsys) -> None:
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-start-stop")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand), encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-start-stop" in out


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 150
    assert ("d1-loop-half", "d1-loop-double") in lr
    assert ("d1-pad-1", "d1-pad-5") in ab
    assert ("ch1-trim", "ch1-filter") in ab
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-half")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-double")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-half" in v for v in _order_violations(swapped, (lr, ab)))


# ----------------------------------------------------------------- layout file


def test_panel_json_matches_builder() -> None:
    assert json.loads(json.dumps(_load_builder().build())) == _panel()


def test_panel_and_reference_validate() -> None:
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    doc = _panel()
    jsonschema.Draft202012Validator(panel_schema).validate(doc)
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())
    assert "measured" not in doc and "scaffold" not in doc
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids))
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
        assert c["fig"], c["id"]


def test_every_panel_wire_is_bound_or_hinted_by_the_exported_map() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    rev7 = next(m for m in export["maps"] if m["nameMatch"] == "DDJ-REV7")
    known = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in rev7["bindings"]}
    known |= {(h["source"]["ch"], h["source"]["kind"], h["source"]["id"]) for h in rev7.get("hints", [])}
    bound = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in rev7["bindings"]}
    n_bound = 0
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            key = (wire["ch"], wire["kind"], wire["id"])
            assert key in known, f"{c['id']} sends {key}, which REV7_MAP neither binds nor hints"
        if (c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"]) in bound:
            n_bound += 1
    assert n_bound >= 55


# ----------------------------------------------------------------- route and skin


def test_practice_route_serves_rev7() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "ddj-rev7" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/ddj-rev7")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == 123


def test_rev7_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows
