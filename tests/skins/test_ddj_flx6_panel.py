"""requirement: SKIN-13169 (DDJ-FLX6 practice replica, issue #10872, ADR-0137)

[if] the FLX6 practice panel, skin, or route regress [then] broken, [else stop].
if panel.json or panel.reference.json drifts from build_flx6_panel.py output then broken
if the shipped FLX6 pair fails control_position_error (PASS, p95 <= 8 px, max <= 15 px) then broken
if any panel midi or shift_midi wire is not bound or hinted in FLX6_MAP then broken
if contrast_check fails the FLX6 practice skin manifest then broken
if GET /api/v1/practice/devices/ddj-flx6 does not answer 200 with 104 controls then broken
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
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_flx6_panel.py"
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-flx6"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-ddj-flx6" / "skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 104

pytestmark = pytest.mark.requirement("SKIN-13169")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_flx6_panel", BUILDER)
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


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_flx6_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error does not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    """[if] p95 > 8 px or max > 15 px at 1000 px width [then] broken, [else stop]."""
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata [then] broken, [else stop]."""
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
    for b in ref["controls"]:
        assert b["px"] is not None
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]


def test_repeat_pass_is_within_recorded_spread() -> None:
    """[if] repeat trace spread exceeds recorded repeat_spread_mm [then] broken, [else stop]."""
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
    """[if] a 20 mm play-pause shift still PASSes position error [then] broken, [else stop]."""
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
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-in", "d1-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch3-trim", "ch1-trim") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-in" in v and "d1-out" in v for v in _order_violations(swapped, (lr, ab)))


def test_layout_geometry_and_ids() -> None:
    """[if] a control escapes 676x345.7 mm or ids repeat [then] broken, [else stop]."""
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (676.0, 345.7)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "FLX6_MAP"
    assert "measured" not in doc


def test_files_validate_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())


def test_every_panel_wire_is_bound_or_hinted_by_the_exported_map() -> None:
    """[if] a panel wire is missing from FLX6_MAP bindings or hints [then] broken, [else stop]."""
    export = json.loads(DEVICE_MAPS.read_text())
    maps = [m for m in export["maps"] if m.get("nameMatch") == "DDJ-FLX6"]
    assert len(maps) == 1
    sources = {
        (s["ch"], s["kind"], s["id"])
        for s in [b["source"] for b in maps[0]["bindings"]] + [h["source"] for h in maps[0].get("hints", [])]
    }
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            assert (wire["ch"], wire["kind"], wire["id"]) in sources, (c["id"], wire)


def test_shipped_flx6_skin_meets_aa() -> None:
    """[if] practice skin contrast_check fails WCAG AA [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_skin_manifest_has_no_vendor_imagery() -> None:
    """[if] the skin manifest lists photo or logo references [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    assert manifest.get("inspired_by_note") == "works with DDJ-FLX6 MIDI; schematic replica, no vendor marks"
    assert manifest.get("evidence", {}).get("references") == []


def test_route_lists_and_serves_flx6(client: TestClient) -> None:
    """[if] GET practice device is not 200 with 104 controls [then] broken, [else stop]."""
    assert "ddj-flx6" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/ddj-flx6")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
