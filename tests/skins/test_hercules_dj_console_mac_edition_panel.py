"""requirement: SKIN-13474

if the Mac Edition panel fails control_position_error thresholds then broken
if panel json drifts from build_hercules_dj_console_mac_edition_panel.py output then broken
if a panel wire is neither bound nor hinted by HERCULES_DJ_CONSOLE_MAC_EDITION_MAP then broken
if contrast_check on practice-hercules-dj-console-mac-edition skin.json fails then broken
if GET /api/v1/practice/devices/hercules-dj-console-mac-edition does not answer 200 then broken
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
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-dj-console-mac-edition"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_hercules_dj_console_mac_edition_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-hercules-dj-console-mac-edition" / "skin.json"
CONTROL_COUNT = 45
NAME_MATCH = r"Hercules\s+DJ\s+Console(?:\s+Mac\s+Edition)?(?:$|\s+Port|\s+MIDI)"


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_mac_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _mac_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


@pytest.mark.requirement("SKIN-13474")
def test_shipped_measured_pair_passes_control_position_error(capsys) -> None:
    """[if] control_position_error p95>8px or max>15px [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15


@pytest.mark.requirement("SKIN-13474")
def test_reference_is_measured_with_repeat_trace() -> None:
    """[if] reference not measured with repeat_spread [then] broken, [else stop]."""
    ref = _reference()
    assert ref["measured"] is True
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 5
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        box = trace["panel_px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] + 1 and box["y0"] <= y0 < y1 <= box["y1"] + 1
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.2, row["id"]


@pytest.mark.requirement("SKIN-13474")
def test_builder_pin_matches_shipped_files() -> None:
    """[if] panel drifts from builder [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


@pytest.mark.requirement("SKIN-13474")
def test_pair_validates_against_schemas() -> None:
    """[if] panel json invalid [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    assert panel_doc["device_map"] == "HERCULES_DJ_CONSOLE_MAC_EDITION_MAP"


@pytest.mark.requirement("SKIN-13474")
def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """[if] a midi wire is not in the map [then] broken, [else stop]."""
    dmap = _mac_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for c in _panel()["controls"]:
        wire = c.get("midi")
        if wire is None:
            continue
        key = _wire_key(wire)
        assert key in bound or key in hinted, f"{c['id']} wire {key} missing from map"
    carried = Counter(_wire_key(c["midi"]) for c in _panel()["controls"] if c.get("midi"))
    assert max(carried.values()) == 1


@pytest.mark.requirement("SKIN-13474")
def test_practice_skin_manifest_meets_aa() -> None:
    """[if] contrast_check fails [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


@pytest.mark.requirement("SKIN-13474")
def test_route_lists_and_serves_device() -> None:
    """[if] GET practice device not 200 [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert "hercules-dj-console-mac-edition" in devices
    r = client.get("/api/v1/practice/devices/hercules-dj-console-mac-edition")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1"
    assert len(doc["controls"]) == CONTROL_COUNT


@pytest.mark.requirement("SKIN-13474")
def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    """[if] 20mm shift still passes position error [then] broken, [else stop]."""
    cand = copy.deepcopy(_panel())
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


@pytest.mark.requirement("SKIN-13474")
def test_deck_order_matches_reference() -> None:
    """[if] neighbour order wrong [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert ("d1-play-pause", "d2-play-pause") in lr or ("d2-play-pause", "d1-play-pause") in lr
    assert not _order_violations(_panel(), (lr, ab))
