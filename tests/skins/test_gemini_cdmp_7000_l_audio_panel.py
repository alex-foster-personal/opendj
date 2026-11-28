"""requirement: SKIN-13460 (Gemini CDMP-7000 L audio practice replica, ADR-0137).

[if] the Gemini CDMP-7000 L practice panel, skin, or route regress [then] broken, [else stop].
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import (
    _mm_from_px_row,
    _neighbour_pairs,
    _order_violations,
)

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_gemini_cdmp_7000_l_audio_panel.py"
DEVICE = ROOT / "tools/deck-diagrams/devices/gemini-cdmp-7000-l-audio"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data/skins/practice-gemini-cdmp-7000-l-audio/skin.json"
MAPS = ROOT / "apps/audio-engine/maps/device-maps.json"
SCHEMA_DIR = ROOT / "tools/deck-diagrams/schema"
CONTROL_COUNT = 125

pytestmark = pytest.mark.requirement("SKIN-13460")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_gemini_cdmp_7000_l_audio_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _wire_key(wire: dict) -> tuple[int, str, int]:
    return wire["ch"], wire["kind"], wire["id"]


def _gemini_export() -> dict:
    rows = [m for m in json.loads(MAPS.read_text())["maps"] if m["nameMatch"] == "CDMP-7000 L"]
    assert len(rows) == 1, "GEMINI_CDMP7000_L_MAP must export once"
    return rows[0]


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_gemini_cdmp_7000_l_audio_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_control_position_error_passes(capsys) -> None:
    """[if] control_position_error is not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_position_thresholds_nonzero() -> None:
    """[if] p95 > 8 px or max > 15 px at 1000 px panel width [then] broken, [else stop]."""
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata or px/mm mismatch [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    trace = ref["trace"]
    assert trace["source_pdf_sha256"] == ("cec06edcbc28f996c118b5a458dc67949b8d253d9b0cb224a9824d4ebe94b210")
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert trace["repeat_spread_mm"] > 0
    assert len(trace["repeat_pass"]) >= 3
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        assert abs(row["x"] - x_mm) <= 0.06, row["id"]
        assert abs(row["y"] - y_mm) <= 0.06, row["id"]
        assert abs(row["w"] - w_mm) <= 0.06, row["id"]
        assert abs(row["h"] - h_mm) <= 0.06, row["id"]


def test_negative_moved_play_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20 mm d1-play shift still PASSes position error [then] broken, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play" in out


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    pairs = _neighbour_pairs(_reference())
    assert len(pairs[0]) + len(pairs[1]) >= 40
    viol = _order_violations(_panel(), pairs)
    assert not viol, viol


def test_deck1_wires_are_bound_or_hinted() -> None:
    """[if] a deck-1 wire is missing from GEMINI_CDMP7000_L_MAP [then] broken, [else stop]."""
    dmap = _gemini_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    assert not (bound & hinted)
    for c in _panel()["controls"]:
        if not c["id"].startswith("d1-"):
            continue
        wire = c.get("midi")
        if wire is None:
            continue
        key = _wire_key(wire)
        assert key in bound or key in hinted, f"{c['id']} sends {key}"


def test_deck2_controls_are_unwired() -> None:
    """[if] a deck-2 control carries a wire [then] broken, [else stop]."""
    for c in _panel()["controls"]:
        if c["id"].startswith("d2-"):
            assert c.get("midi") is None, c["id"]


def test_layout_geometry_schema_and_contrast() -> None:
    """[if] geometry, schema, or contrast_check fails [then] broken, [else stop]."""
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (720.0, 315.0)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "GEMINI_CDMP7000_L_MAP"
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(doc)
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows
    carried = Counter(_wire_key(c["midi"]) for c in doc["controls"] if c.get("midi"))
    assert max(carried.values()) == 1


def test_practice_route_lists_and_serves_device(client: TestClient) -> None:
    """[if] GET /api/v1/practice/devices/gemini-cdmp-7000-l-audio is not 200 [then] broken, [else stop]."""
    assert "gemini-cdmp-7000-l-audio" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/gemini-cdmp-7000-l-audio")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
