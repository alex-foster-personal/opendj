"""requirement: SKIN-10858

if the shipped DDJ-SB panel and measured reference fail control_position_error thresholds then broken
if the DDJ-SB reference is not a measurement (measured true, a px box per control that converts to its mm) then broken
if the DDJ-SB repeat spread is zero (one trace copied) or above 1 mm then broken
if panel.json or panel.reference.json drifts from build_ddj_sb_panel.py output then broken
if a DDJ-SB panel wire (midi or shift_midi) is neither bound nor hinted by the exported DDJ-SB map then broken
if MASTER LEVEL, HEADPHONES VOL or FILTER FADE carry a wire, or the export hints channel 16, then broken
if the DDJ-SB pair fails the panel layout or reference JSON Schema then broken
if the DDJ-SB layout breaks a left-right or above-below neighbour order from the reference then broken
if a 20 mm shift of d1-play-pause still passes control_position_error then broken
if GET /api/v1/practice/devices does not list ddj-sb or its layout is not served then broken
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
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-sb"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_ddj_sb_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-ddj-sb" / "skin.json"
CONTROL_COUNT = 61
NAME_MATCH = "DDJ-SB(?:$|[^0-9])"


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_ddj_sb_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _sb_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1, "DDJ-SB must be exported exactly once (DEVICE_MAP_REGISTRY)"
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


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
    assert ref["panel"] == panel_doc["panel"] == {"w": 487.0, "d": 271.2}
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    w_px, h_px = trace["image_px"]
    box = trace["panel_px"]
    assert 0 <= box["x0"] < box["x1"] < w_px and 0 <= box["y0"] < box["y1"] < h_px
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 5
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] and box["y0"] <= y0 < y1 <= h_px, row["id"]
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_jog_and_pads_are_square_in_the_reference() -> None:
    by_id = {c["id"]: c for c in _reference()["controls"]}
    for cid in ("d1-jog", "d2-jog", "d1-pad-1", "d2-pad-4"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 1.0, (cid, c["w"], c["h"])
    assert 120 <= by_id["d1-jog"]["w"] <= 136, "jog platter about the 128 mm the spec sheet lists"


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 80
    assert ("d1-play-pause", "d1-cue") in lr
    assert ("ch1-ch-fader", "ch2-ch-fader") in lr
    assert ("d1-pad-1", "d1-play-pause") in ab
    assert ("d1-play-pause", "d2-play-pause") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-play-pause")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-cue")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-play-pause" in v and "d1-cue" in v for v in _order_violations(swapped, (lr, ab)))


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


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


def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """The same join rule as resolveControl in practice-bindings.ts, over the committed export."""
    dmap = _sb_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    assert not (bound & hinted), "a hint on a bound source would never show"
    panel_doc = _panel()
    assert panel_doc["device_map"] == "DDJ_SB_MAP"
    n_bound = 0
    for c in panel_doc["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} sends {key}, which DDJ-SB neither binds nor hints"
        n_bound += c["midi"] is not None and _wire_key(c["midi"]) in bound
    assert n_bound >= 35, n_bound
    carried = Counter(_wire_key(c["midi"]) for c in panel_doc["controls"] if c["midi"] is not None)
    assert max(carried.values()) == 1
    assert (1, "note", 0x3F) in carried and (2, "note", 0x3F) in carried, "SHIFT is a per-deck rubber"


def test_analog_controls_are_unwired_not_placeholders() -> None:
    """Analog MASTER LEVEL / HEADPHONES VOL and local-LED FILTER FADE carry midi null, never a fake wire (#12042)."""
    by_id = {c["id"]: c for c in _panel()["controls"]}
    for cid in ("master-level", "phones-vol", "filter-fade"):
        assert by_id[cid]["midi"] is None, cid
        assert by_id[cid]["shift_midi"] is None, cid
    dmap = _sb_export()
    sources = [b["source"] for b in dmap["bindings"]] + [h["source"] for h in dmap.get("hints", [])]
    assert all(s["ch"] != 16 for s in sources), "no channel-16 placeholder wires"


def test_two_decks_translate_except_outer_tempo_strip() -> None:
    by_id = {c["id"]: c for c in _panel()["controls"]}
    shifts = {
        cid: by_id[f"d2-{cid}"]["x"] - by_id[f"d1-{cid}"]["x"]
        for cid in ("jog", "play-pause", "cue", "sync", "shift", "pad-1")
    }
    assert all(250 <= dx <= 280 for dx in shifts.values()), shifts
    assert by_id["d1-tempo"]["x"] < by_id["d1-jog"]["x"]
    assert by_id["d2-tempo"]["x"] > by_id["d2-jog"]["x"]
    assert by_id["d1-vinyl"]["x"] < by_id["d1-jog"]["x"]
    assert by_id["d2-vinyl"]["x"] > by_id["d2-jog"]["x"]
    assert by_id["d1-key-lock"]["x"] < by_id["d1-jog"]["x"]
    assert by_id["d2-key-lock"]["x"] > by_id["d2-jog"]["x"]


def test_practice_skin_manifest_meets_aa() -> None:
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"] == "tools/deck-diagrams/devices/ddj-sb/panel.json"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_sb() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "ddj-sb" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/ddj-sb")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1" and len(doc["controls"]) == CONTROL_COUNT
