"""requirement: SKIN-13491

if the shipped Steel panel and measured reference fail control_position_error thresholds then broken
if the Steel reference is not a measurement (measured true, a px box per control that converts to its mm) then broken
if the Steel repeat spread is zero (one trace copied) or above 1 mm then broken
if panel.json or panel.reference.json drifts from build_hercules_dj_control_steel_panel.py output then broken
if a Steel panel wire (midi or shift_midi) is neither bound nor hinted by the exported Steel map then broken
if the Steel pair fails the panel layout or reference JSON Schema then broken
if the Steel layout breaks a left-right or above-below neighbour order from the reference then broken
if a 20 mm shift of d1-play-toggle still passes control_position_error then broken
if two Steel hit targets share one rectangle or a keypad key lacks its SHIFT wire then broken (SKIN-13504)
if GET /api/v1/practice/devices does not list hercules-dj-control-steel or its layout is not served then broken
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
DEVICE_ID = "hercules-dj-control-steel"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / DEVICE_ID
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_hercules_dj_control_steel_panel.py"
SCHEMA_DIR = ROOT / "tools/deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps/audio-engine/maps/device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-hercules-dj-control-steel" / "skin.json"
CONTROL_COUNT = 76
NAME_MATCH = "DJ Control Steel"


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_dj_control_steel_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _steel_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1, "DJ Control Steel must be exported exactly once (DEVICE_MAP_REGISTRY)"
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


@pytest.mark.requirement("SKIN-13491")
def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error thresholds fail [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0, "a layout identical to its reference proves nothing"


@pytest.mark.requirement("SKIN-13491")
def test_reference_is_a_measurement() -> None:
    """[if] reference trace is incomplete [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 350.0, "d": 252.0}
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    w_px, h_px = trace["image_px"]
    box = trace["panel_px"]
    assert 0 <= box["x0"] < box["x1"] < w_px and 0 <= box["y0"] < box["y1"] < h_px
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    repeat = trace.get("repeat_controls") or trace.get("repeat_pass") or {}
    assert len(repeat) >= 5
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] and box["y0"] <= y0 < y1 <= h_px, row["id"]
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


@pytest.mark.requirement("SKIN-13491")
def test_jog_and_pads_are_square_in_the_reference() -> None:
    """[if] jog or pad boxes are not square [then] broken, [else stop]."""
    by_id = {c["id"]: c for c in _reference()["controls"]}
    for cid in ("d1-jog", "d2-jog", "d1-hot-cue-a", "d2-hot-cue-d"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 2.0, (cid, c["w"], c["h"])
    assert 48 <= by_id["d1-jog"]["w"] <= 72, "jog platter size from manual fig 17"


@pytest.mark.requirement("SKIN-13491")
def test_relative_order_matches_reference() -> None:
    """[if] panel order drifts from reference neighbours [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 60
    assert ("d1-play-toggle", "d1-cue") in lr or ("d1-cue", "d1-play-toggle") in lr
    assert ("ch1-fader", "ch2-fader") in lr or ("ch2-fader", "ch1-fader") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-play-toggle")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-cue")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-play-toggle" in v and "d1-cue" in v for v in _order_violations(swapped, (lr, ab)))


@pytest.mark.requirement("SKIN-13491")
def test_negative_control_moved_play_toggle_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20 mm shift still passes position error [then] broken, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-toggle")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-toggle" in out


@pytest.mark.requirement("SKIN-13491")
def test_builder_pin() -> None:
    """[if] panel files drift from the builder [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()
    assert builder.repeat_spread_mm() == _reference()["trace"]["repeat_spread_mm"]


@pytest.mark.requirement("SKIN-13491")
def test_pair_validates_against_schemas() -> None:
    """[if] panel JSON Schema validation fails [then] broken, [else stop]."""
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


@pytest.mark.requirement("SKIN-13491")
def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """[if] a panel wire is missing from the export map [then] broken, [else stop]."""
    dmap = _steel_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    assert not (bound & hinted), "a hint on a bound source would never show"
    panel_doc = _panel()
    assert panel_doc["device_map"] == "HERCULES_DJ_CONTROL_STEEL_MAP"
    n_bound = 0
    for c in panel_doc["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} sends {key}, which Steel neither binds nor hints"
        n_bound += int(_wire_key(c["midi"]) in bound)
    assert n_bound >= 45, n_bound
    carried = Counter(_wire_key(c["midi"]) for c in panel_doc["controls"])
    assert max(carried.values()) == 1, "each wire identity maps to one hit target"
    assert (1, "cc", 115) in carried and (1, "cc", 116) in carried, "SHIFT is per-wing rubber"


@pytest.mark.requirement("SKIN-13504")
def test_keypad_is_one_hit_target_per_key_with_shift_wire() -> None:
    """[if] stacked keypad targets hide A-F or a key lacks shift_midi [then] broken, [else stop]."""
    controls = _panel()["controls"]
    rects = Counter((c["x"], c["y"], c["w"], c["h"]) for c in controls)
    stacked = [c["id"] for c in controls if rects[(c["x"], c["y"], c["w"], c["h"])] > 1]
    assert not stacked, f"overlapping hit targets: {stacked}"
    by_id = {c["id"]: c for c in controls}
    for deck, base in ((1, 100), (2, 106)):
        for i, slot in enumerate("abcdef"):
            key = by_id[f"d{deck}-hot-cue-{slot}"]
            assert key["shift_midi"] == {"ch": 1, "kind": "cc", "id": base + i}, key["id"]
    assert not any("hot-cue-g" in c["id"] or "shift-hot-cue" in c["id"] for c in controls)
    shifted = {_wire_key(c["shift_midi"]) for c in controls if c["shift_midi"]}
    bound = {_wire_key(b["source"]) for b in _steel_export()["bindings"]}
    assert {(1, "cc", 100), (1, "cc", 101), (1, "cc", 106), (1, "cc", 107)} <= shifted & bound, "G-H stay bound"


@pytest.mark.requirement("SKIN-13491")
def test_two_decks_mirror_across_centre() -> None:
    """[if] deck 2 is not a mirror of deck 1 [then] broken, [else stop]."""
    by_id = {c["id"]: c for c in _panel()["controls"]}
    d1, d2 = by_id["d1-jog"], by_id["d2-jog"]
    c1 = d1["x"] + d1["w"] / 2
    c2 = d2["x"] + d2["w"] / 2
    assert abs((c1 + c2) / 2 - 175.0) <= 8.0, (c1, c2)
    assert 200 <= c2 - c1 <= 230, c2 - c1
    assert by_id["d1-pitch"]["x"] < c1 < by_id["d2-pitch"]["x"], "pitch faders sit on the outer wings"


@pytest.mark.requirement("SKIN-13491")
def test_practice_skin_manifest_meets_aa() -> None:
    """[if] contrast_check fails the practice skin [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"].endswith(f"{DEVICE_ID}/panel.json")
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


@pytest.mark.requirement("SKIN-13491")
def test_route_lists_and_serves_steel() -> None:
    """[if] GET /api/v1/practice/devices/hercules-dj-control-steel is not 200 [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert DEVICE_ID in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get(f"/api/v1/practice/devices/{DEVICE_ID}")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1" and len(doc["controls"]) == CONTROL_COUNT
