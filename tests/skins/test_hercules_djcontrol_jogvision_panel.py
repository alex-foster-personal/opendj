"""requirement: SKIN-13503 (Hercules DJControl Jogvision practice replica, issue #10934)

[if] the Jogvision practice panel, skin, or route regress [then] broken, [else stop].
"""

from __future__ import annotations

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

ROOT = Path(__file__).resolve().parents[2]
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-djcontrol-jogvision"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_hercules_djcontrol_jogvision_panel.py"
SKIN = ROOT / "data" / "skins" / "practice-hercules-djcontrol-jogvision" / "skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 36
NAME_MATCH = "DJControl Jogvision"

pytestmark = pytest.mark.requirement("SKIN-13503")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_djcontrol_jogvision_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _jogvision_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_hercules_djcontrol_jogvision_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_control_position_error_passes(capsys) -> None:
    """[if] control_position_error does not PASS (p95>8 or max>15 px) [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15


def test_reference_measured_trace() -> None:
    """[if] panel.reference.json is not measured with px boxes [then] broken, [else stop]."""
    ref = _reference()
    assert ref["measured"] is True
    trace = ref["trace"]
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["source_pdf_sha256"]) == 64
    for row in ref["controls"]:
        assert len(row["px"]) == 4


def test_pair_validates_against_schemas() -> None:
    """[if] panel JSON fails schema validation [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    assert "scaffold" not in panel_doc and "measured" not in panel_doc


def test_every_wire_is_bound_or_hinted() -> None:
    """[if] a panel wire is neither bound nor hinted in the export [then] broken, [else stop]."""
    dmap = _jogvision_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for c in _panel()["controls"]:
        for wire in (c["midi"], c.get("shift_midi")):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} wire {key} missing from map"


def test_contrast_check_passes() -> None:
    """[if] contrast_check on the practice skin does not exit 0 [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_practice_route_lists_and_serves_device(client: TestClient) -> None:
    """[if] GET /api/v1/practice/devices/hercules-djcontrol-jogvision is not 200 [then] broken, [else stop]."""
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert "hercules-djcontrol-jogvision" in devices
    r = client.get("/api/v1/practice/devices/hercules-djcontrol-jogvision")
    assert r.status_code == 200
    body = r.json()
    assert body["format"] == "opendj-panel-layout/1"
    assert len(body["controls"]) == CONTROL_COUNT


def test_skin_manifest_points_at_panel() -> None:
    """[if] the skin manifest does not reference this panel and map [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"].endswith("hercules-djcontrol-jogvision/panel.json")
    assert manifest["controls"]["device_map"] == "HERCULES_DJCONTROL_JOGVISION_MAP"
    assert "vendor" not in manifest["display_name"].lower()
    assert re.search(r"logo|photo", manifest["inspired_by_note"], re.I) is None


@pytest.mark.requirement("SKIN-13558")
def test_pads_and_buttons_overlap_no_other_control() -> None:
    """[if] a pad or button box overlaps another control (pointer cannot reach it) [then] broken, [else stop]."""
    controls = _panel()["controls"]
    for a in controls:
        if a["type"] not in ("pad", "button"):
            continue
        for b in controls:
            if b is a:
                continue
            overlap = (
                a["x"] < b["x"] + b["w"]
                and b["x"] < a["x"] + a["w"]
                and a["y"] < b["y"] + b["h"]
                and b["y"] < a["y"] + a["h"]
            )
            assert not overlap, f"{a['id']} overlaps {b['id']}"


@pytest.mark.requirement("SKIN-13558")
def test_shift_layer_resolves_to_hints() -> None:
    """[if] SHIFT is not a bound modifier or a shifted pad wire is bound [then] broken, [else stop]."""
    dmap = _jogvision_export()
    bound = {_wire_key(b["source"]): b["action"]["type"] for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    controls = {c["id"]: c for c in _panel()["controls"]}
    for deck in (1, 2):
        shift = controls[f"d{deck}-shift"]
        assert bound[_wire_key(shift["midi"])] == "shift_modifier"
        pads = [c for c in controls.values() if c["id"].startswith(f"d{deck}-hot-cue-")]
        assert len(pads) == 4
        for pad in pads:
            assert pad["shift_midi"] is not None, pad["id"]
            key = _wire_key(pad["shift_midi"])
            assert key in hinted and key not in bound, f"{pad['id']} shifted wire {key}"
