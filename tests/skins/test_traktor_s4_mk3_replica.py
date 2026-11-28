"""requirement: SKIN-10492

if the shipped Traktor Kontrol S4 MK3 panel and measured reference fail control_position_error thresholds then broken
if the S4 MK3 reference is not a measurement (measured true, a px box per control that converts to its mm) then broken
if the S4 MK3 repeat spread is zero (one read copied) or above 1 mm then broken
if panel.json or panel.reference.json drifts from build_traktor_s4_mk3_panel.py output then broken
if any S4 MK3 control carries a wire identity (midi or shift_midi not null), or the builder still invents one, then broken
if the panel layout schema accepts a control with no midi key, or an out-of-range wire, then broken
if the S4 MK3 pair fails the panel layout or reference JSON Schema then broken
if the S4 MK3 layout breaks a left-right or above-below neighbour order from the reference then broken
if a 20 mm shift of d1-play-pause still passes control_position_error then broken
if GET /api/v1/practice/devices does not list traktor-s4-mk3 or its layout is not served then broken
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
DEVICE = "traktor-s4-mk3"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / DEVICE
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_traktor_s4_mk3_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / f"practice-{DEVICE}" / "skin.json"
CONTROL_COUNT = 139


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_traktor_s4_mk3_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


# ----------------------------------------------------------------- position


def test_shipped_measured_pair_passes(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0, "a layout identical to its reference proves nothing"


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 542.0, "d": 339.0}
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    assert len(trace["panel_size_pdf_sha256"]) == 64
    w_px, h_px = trace["image_px"]
    box = trace["panel_px"]
    assert 0 <= box["x0"] < box["x1"] < w_px and 0 <= box["y0"] < box["y1"] < h_px
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 5
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] and box["y0"] <= y0 < y1 <= box["y1"], row["id"]
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_jogs_knobs_and_keys_are_square_in_the_reference() -> None:
    by_id = {c["id"]: c for c in _reference()["controls"]}
    for cid in ("d1-jog", "d2-jog", "d1-cue", "d2-play-pause", "d1-deck-a", "ch-a-hi", "master-level"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 1.0, (cid, c["w"], c["h"])
    assert 150 <= by_id["d1-jog"]["w"] <= 160, "jog rim about 154 mm across in the rendering"


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 300
    assert ("d1-deck-a", "d1-deck-c") in lr
    assert ("ch-c-fader", "ch-a-fader") in lr
    assert ("d1-pad-1", "d1-pad-5") in ab
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("d1-play-pause", "d2-play-pause") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-deck-a")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-deck-c")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-deck-a" in v and "d1-deck-c" in v for v in _order_violations(swapped, (lr, ab)))


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


# ----------------------------------------------------------------- data integrity


def test_builder_pin() -> None:
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()
    assert builder.repeat_spread_mm() == _reference()["trace"]["repeat_spread_mm"]


def test_pair_validates_against_schemas() -> None:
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
        assert c["fig"] and c["label"] and c["does"], c["id"]


def test_no_wire_is_invented() -> None:
    """HID-only unit: every control declares wire unavailable; the builder must not invent keys."""
    panel_doc = _panel()
    assert panel_doc["device_map"] == "TRAKTOR_S4_MK3_MAP"
    for c in panel_doc["controls"]:
        assert "midi" in c and c["midi"] is None, c["id"]
        assert c["shift_midi"] is None, c["id"]
    wire_src = panel_doc["sources"]["wire"]
    assert "synthetic" not in wire_src
    assert "null" in wire_src
    builder = load_builder()
    assert not hasattr(builder, "_assign_wires")
    assert not hasattr(builder, "HINT_CH")


def test_schema_still_requires_a_midi_key() -> None:
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    validator = jsonschema.Draft202012Validator(panel_schema)
    panel_doc = copy.deepcopy(_panel())
    del panel_doc["controls"][0]["midi"]
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(panel_doc)
    panel_doc = copy.deepcopy(_panel())
    panel_doc["controls"][0]["midi"] = {"ch": 17, "kind": "note", "id": 0}
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(panel_doc)


def test_two_decks_are_a_translation_not_a_mirror() -> None:
    by_id = {c["id"]: c for c in _panel()["controls"]}
    shifts = {
        cid: by_id[f"d2-{cid}"]["x"] - by_id[f"d1-{cid}"]["x"]
        for cid in ("jog", "play-pause", "cue", "tempo", "browse", "move", "loop", "pad-1", "shift")
    }
    # The right deck is the left deck moved 1486 px (361.8 mm) to the right, not flipped.
    assert all(358 <= dx <= 366 for dx in shifts.values()), shifts
    assert by_id["d2-deck-b"]["x"] < by_id["d2-deck-d"]["x"]


def test_mixer_channels_read_c_a_b_d() -> None:
    by_id = {c["id"]: c for c in _panel()["controls"]}
    xs = [by_id[f"ch-{letter}-fader"]["x"] for letter in "cabd"]
    assert xs == sorted(xs), xs
    assert by_id["ch-c-fader"]["x"] > by_id["d1-tempo"]["x"] and by_id["ch-d-fader"]["x"] < by_id["d2-tempo"]["x"]


# ----------------------------------------------------------------- contrast and route


def test_practice_skin_manifest_meets_aa() -> None:
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"] == f"tools/deck-diagrams/devices/{DEVICE}/panel.json"
    assert manifest["controls"]["device_map"] == "TRAKTOR_S4_MK3_MAP"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_the_device() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert DEVICE in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get(f"/api/v1/practice/devices/{DEVICE}")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1" and len(doc["controls"]) == CONTROL_COUNT
