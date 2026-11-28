"""requirement: SKIN-13453 (DJ-Tech Mix-101 practice replica, ADR-0137)

[if] the Mix-101 practice panel, skin, or route regress [then] broken, [else stop].
"""

from __future__ import annotations

import copy
import importlib.util
import json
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
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "dj-tech-mix-101"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_dj_tech_mix_101_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-dj-tech-mix-101" / "skin.json"
CONTROL_COUNT = 26
NAME_MATCH = "MIX[\\s_-]*101"

pytestmark = pytest.mark.requirement("SKIN-13453")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_dj_tech_mix_101_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _map_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


def test_shipped_measured_pair_passes_position_error(capsys) -> None:
    """[if] control_position_error is not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15


def test_contrast_check_passes_mix101_skin() -> None:
    """[if] contrast_check does not exit 0 on the Mix-101 skin [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_every_panel_wire_is_bound_or_hinted() -> None:
    """[if] a panel midi wire is absent from DJ_TECH_MIX_101_MAP [then] broken, [else stop]."""
    dmap = _map_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for c in _panel()["controls"]:
        for wire in (c["midi"], c.get("shift_midi")):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} wire {key} not in map"
    carried = Counter(_wire_key(c["midi"]) for c in _panel()["controls"])
    assert max(carried.values()) == 1


def test_route_serves_dj_tech_mix_101() -> None:
    """[if] GET /api/v1/practice/devices/dj-tech-mix-101 is not 200 [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "dj-tech-mix-101" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/dj-tech-mix-101")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1"
    assert len(doc["controls"]) == CONTROL_COUNT


def test_builder_pin_and_reference_measurement() -> None:
    """[if] panel files drift from the builder or reference lacks trace metadata [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()
    ref = _reference()
    assert ref["measured"] is True
    trace = ref["trace"]
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 3
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        assert abs(row["x"] - x_mm) <= 0.06, row["id"]
        assert abs(row["y"] - y_mm) <= 0.06, row["id"]


def test_negative_moved_play_fails_position_error(tmp_path: Path, capsys) -> None:
    """[if] a 20mm play shift still PASSes position error [then] broken, [else stop]."""
    cand = copy.deepcopy(_panel())
    row = next(r for r in cand["controls"] if r["id"] == "play")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    assert "play" in capsys.readouterr().out


def test_pair_validates_and_order_matches_reference() -> None:
    """[if] schemas fail or neighbour order breaks [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    lr, ab = _neighbour_pairs(ref)
    assert len(lr) + len(ab) >= 8
    viol = _order_violations(panel_doc, (lr, ab))
    assert not viol, viol


def test_reference_records_no_fabricated_pdf_hash() -> None:
    """[if] the reference records a PDF digest with no source PDF bytes behind it [then] broken, [else stop]."""
    trace = _reference()["trace"]
    assert trace["source_pdf_sha256"] is None
    assert "unavailable" in trace["source_pdf_note"]
    assert len(trace["source_image_sha256"]) == 64
