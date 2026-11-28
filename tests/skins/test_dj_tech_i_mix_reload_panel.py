"""requirement: SKIN-16445

[if] i-Mix Reload practice replica panel, skin, or route regress [then] broken, [else stop].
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
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_dj_tech_i_mix_reload_panel.py"
DEVICE = ROOT / "tools/deck-diagrams/devices/dj-tech-i-mix-reload"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data/skins/practice-dj-tech-i-mix-reload/skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps/audio-engine/maps/device-maps.json"
NAME_MATCH = "(?:DJ-Tech\\s+)?i-Mix\\s+Reload(?:$|\\s+MIDI|\\s+\\d)"
CONTROL_COUNT = 65

pytestmark = pytest.mark.requirement("SKIN-16445")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_dj_tech_i_mix_reload_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


def test_builder_pin() -> None:
    """[if] panel files drift from build_dj_tech_i_mix_reload_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_position_error_thresholds() -> None:
    """[if] p95 exceeds 8 px or max exceeds 15 px at 1000 px [then] broken, [else stop]."""
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured metadata or px boxes [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 360.0, "d": 255.0}
    trace = ref["trace"]
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_pdf_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 5
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_negative_moved_play_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20 mm play shift still PASSes position error [then] broken, [else stop]."""
    cand = copy.deepcopy(_panel())
    row = next(r for r in cand["controls"] if r["id"] == "d1-play")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play" in out


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks a reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 20
    assert not _order_violations(_panel(), (lr, ab))


def test_schemas_and_geometry() -> None:
    """[if] schema fails or a control escapes the panel [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    assert "measured" not in panel_doc and "scaffold" not in panel_doc
    ids = [c["id"] for c in panel_doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = panel_doc["panel"]["w"], panel_doc["panel"]["d"]
    for c in panel_doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0 and c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]


def test_every_panel_wire_is_in_the_map_once() -> None:
    """[if] a panel wire is missing from the map, drawn twice, or a map wire goes unaccounted [then] broken, [else stop]."""
    builder = load_builder()
    dmap = _export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    allowed = bound | hinted
    seen: list[tuple[int, str, int]] = []
    for c in _panel()["controls"]:
        for wire in (c["midi"], c.get("shift_midi")):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in allowed, f"{c['id']} wire {key} not in map"
            seen.append(key)
    assert len(seen) == len(set(seen))
    assert allowed - set(seen) == set(builder.UNDRAWN_WIRES)
    assert not set(builder.UNDRAWN_WIRES) & set(seen)


def test_unwired_controls_are_the_chart_gaps() -> None:
    """[if] a key the chart gives no usable hex gains a wire, or another key loses one [then] broken, [else stop]."""
    unwired = sorted(c["id"] for c in _panel()["controls"] if c["midi"] is None)
    assert unwired == ["ch1-low-kill", "d2-point-3", "d2-set"]
    assert all(c["shift_midi"] is None for c in _panel()["controls"])


def test_practice_skin_contrast_passes() -> None:
    """[if] contrast_check does not exit 0 on the skin manifest [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_practice_device_route() -> None:
    """[if] GET /api/v1/practice/devices/dj-tech-i-mix-reload is not 200 [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "dj-tech-i-mix-reload" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/dj-tech-i-mix-reload")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT


def test_no_vendor_marks_in_skin_tree() -> None:
    """[if] the tree gains a logo wordmark or photo path [then] broken, [else stop]."""
    bad = re.compile(r"(dj-tech|i-mix|reload).{0,12}(logo|wordmark|photo)", re.I)
    for path in (PANEL, REFERENCE, SKIN, DEVICE / "device.json"):
        text = path.read_text(encoding="utf-8")
        assert not bad.search(text), path.name
