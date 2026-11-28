"""requirement: SKIN-16856 (DJ TechTools MIDI Fighter Twister practice replica)

[if] panel or reference drifts from the builder [then] broken, [else stop].
[if] control_position_error fails PASS on the shipped pair [then] broken, [else stop].
[if] contrast_check fails the practice skin [then] broken, [else stop].
[if] a panel wire is not bound or hinted by MIDI_FIGHTER_TWISTER_MAP [then] broken, [else stop].
[if] GET /api/v1/practice/devices/dj-techtools-midi-fighter-twister is not 200 with 32 controls [then] broken, [else stop].
"""

from __future__ import annotations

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
DEVICE = "dj-techtools-midi-fighter-twister"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / DEVICE
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_dj_techtools_midi_fighter_twister_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / f"practice-{DEVICE}" / "skin.json"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 32
NAME_MATCH = "Midi Fighter Twister"

pytestmark = pytest.mark.requirement("SKIN-16856")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_dj_techtools_midi_fighter_twister_panel", BUILDER)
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


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_dj_techtools_midi_fighter_twister_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error does not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15 and report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert "measured" not in panel_doc
    assert ref["panel"] == panel_doc["panel"] == {"w": 154.0, "d": 154.0}
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_pass"]) >= 3
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_negative_control_moved_jog_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20mm shift of the deck 1 jog encoder still PASSes position error [then] broken, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "enc-14")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    assert "enc-14" in capsys.readouterr().out


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 12
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_pair_validates_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    ids = [c["id"] for c in panel_doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    for c in panel_doc["controls"]:
        assert c["fig"] and c["label"] and c["does"], c["id"]
        assert c["x"] >= 0 and c["y"] >= 0, c["id"]
        assert c["x"] + c["w"] <= 154.0 and c["y"] + c["h"] <= 154.0, c["id"]


def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """[if] a midi or shift_midi wire is not in the exported map [then] broken, [else stop]."""
    dmap = _export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for c in _panel()["controls"]:
        for field in ("midi", "shift_midi"):
            wire = c[field]
            if wire is not None:
                key = _wire_key(wire)
                assert key in bound or key in hinted, f"{c['id']} wire {key} is neither bound nor hinted"


def test_encoder_and_switch_wires_follow_bank_1() -> None:
    """[if] encoder n is not ch1 CC n-1, its push not ch2 CC n-1, or any shift_midi is set [then] broken, [else stop]."""
    controls = {c["id"]: c for c in _panel()["controls"]}
    for n in range(1, 17):
        assert controls[f"enc-{n}"]["midi"] == {"ch": 1, "kind": "cc", "id": n - 1}
        assert controls[f"enc-{n}-push"]["midi"] == {"ch": 2, "kind": "cc", "id": n - 1}
    assert all(c["shift_midi"] is None for c in controls.values())


def test_practice_skin_manifest_meets_aa() -> None:
    """[if] practice skin contrast_check fails WCAG AA [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_map"] == "MIDI_FIGHTER_TWISTER_MAP"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_device_dir_has_no_vendor_artwork() -> None:
    """[if] the device dir or skin dir holds an image or PDF (logo, wordmark, photo) [then] broken, [else stop]."""
    banned = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".pdf"}
    for folder in (DEVICE_DIR, SKIN.parent):
        assert not [p.name for p in folder.iterdir() if p.suffix.lower() in banned]


def test_route_lists_and_serves_device() -> None:
    """[if] GET practice device is not 200 with 32 controls [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert DEVICE in devices
    r = client.get(f"/api/v1/practice/devices/{DEVICE}")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
