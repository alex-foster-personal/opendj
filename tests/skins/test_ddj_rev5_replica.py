"""requirement: SKIN-10439, SKIN-16859

if panel.json or panel.reference.json drifts from build_ddj_rev5_panel.py output then broken
if the shipped DDJ-REV5 pair fails control_position_error thresholds or scores zero error then broken
if the reference drops "measured": true or its px boxes do not convert to the recorded mm then broken
if a 20 mm move of d1-play-pause still passes control_position_error then broken
if the DDJ-REV5 layout breaks a left-right or above-below neighbour pair from the reference then broken
if deck 2 is not a pure translation of deck 1 or channel 2 knobs are not mirrored then broken
if the pair fails the panel layout or reference JSON Schema then broken
if GET /api/v1/practice/devices does not list ddj-rev5 with 112 controls then broken
if every DDJ-REV5 panel wire is not a binding or a hint in the exported REV5_MAP then broken
if the DDJ-REV5 practice skin manifest fails WCAG AA contrast then broken
if the DDJ-REV5 device or skin dir holds an image file or display_name names a vendor or model then broken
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
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_ddj_rev5_panel.py"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-rev5"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
CONTROL_COUNT = 112
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN_DIR = ROOT / "data" / "skins" / "practice-ddj-rev5"
SKIN = SKIN_DIR / "skin.json"
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".ico"}


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_ddj_rev5_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


# ----------------------------------------------------------------- builder pin


def test_pair_matches_builder() -> None:
    builder = _load_builder()
    panel = json.loads(json.dumps(builder.build()))
    assert panel == _panel()
    assert json.loads(json.dumps(builder.build_reference(panel))) == _reference()
    assert len(panel["controls"]) == CONTROL_COUNT


# ----------------------------------------------------------------- position veto


def test_shipped_measured_pair_passes(capsys) -> None:  # type: ignore[no-untyped-def]
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    panel, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel["controls"]]
    trace = ref["trace"]
    assert trace["source_pdf_sha256"] and trace["source_image_sha256"]
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand), encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-loop-half", "d1-loop-double") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch1-hi", "ch1-mid") in ab
    assert not _order_violations(_panel(), (lr, ab))


def test_deck2_translates_deck1_and_channel2_mirrors_channel1() -> None:
    ref = _reference()
    by_id = {c["id"]: c for c in ref["controls"]}
    dx = by_id["d2-play-pause"]["x"] - by_id["d1-play-pause"]["x"]
    assert dx > 400
    for cid, row in by_id.items():
        if not cid.startswith("d1-") or "-pad-" in cid or "-mode-" in cid or "-param-" in cid:
            continue
        twin = by_id[cid.replace("d1-", "d2-", 1)]
        assert abs((twin["x"] - row["x"]) - dx) <= 0.11, cid
        assert twin["y"] == row["y"] and twin["w"] == row["w"] and twin["h"] == row["h"], cid
    centre = ref["panel"]["w"] / 2
    for knob in ("trim", "filter", "hi", "mid", "low", "ch-fader"):
        a, b = by_id[f"ch1-{knob}"], by_id[f"ch2-{knob}"]
        assert abs((a["x"] + a["w"] / 2) + (b["x"] + b["w"] / 2) - 2 * centre) <= 2.0, knob


# ----------------------------------------------------------------- schemas and route


def test_pair_validates_against_schemas() -> None:
    layout_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(layout_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())
    panel = _panel()
    ids = [c["id"] for c in panel["controls"]]
    assert len(ids) == len(set(ids))
    for c in panel["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= panel["panel"]["w"] and c["y"] + c["h"] <= panel["panel"]["d"]


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_route_serves_rev5(client: TestClient) -> None:
    assert "ddj-rev5" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/ddj-rev5")
    assert r.status_code == 200
    doc = r.json()
    assert doc["device_map"] == "REV5_MAP" and len(doc["controls"]) == CONTROL_COUNT


def test_schematic_copy_is_unknown_not_pass() -> None:
    ref = copy.deepcopy(_reference()) | {"measured": False}
    assert control_position_error.measure(_panel(), ref).verdict == "UNKNOWN"


# ----------------------------------------------------------------- map wires, contrast and clean room


def test_every_wire_is_bound_or_hinted_in_the_map_export() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    rev5 = next(m for m in export["maps"] if m["nameMatch"] == "DDJ-REV5")
    bound = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in rev5["bindings"]}
    known = bound | {(h["source"]["ch"], h["source"]["kind"], h["source"]["id"]) for h in rev5.get("hints", [])}
    n_bound = 0
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            key = (wire["ch"], wire["kind"], wire["id"])
            assert key in known, f"{c['id']} sends {key}, which REV5_MAP neither binds nor hints"
        if (c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"]) in bound:
            n_bound += 1
    assert n_bound >= 58, n_bound


def test_practice_skin_meets_aa() -> None:
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"] == "tools/deck-diagrams/devices/ddj-rev5/panel.json"
    assert manifest["controls"]["device_map"] == "REV5_MAP"
    assert manifest["practice"]["route"] == "/practice/ddj-rev5"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_no_vendor_marks_in_skin_or_device_dir() -> None:
    for folder in (DEVICE_DIR, SKIN_DIR):
        images = [p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES]
        assert not images, images
    manifest = json.loads(SKIN.read_text())
    name = manifest["display_name"].lower()
    assert not [mark for mark in ("ddj", "rev5", "pioneer", "alphatheta") if mark in name], name
    assert manifest["inspired_by_note"] == "works with DDJ-REV5 MIDI; schematic replica, no vendor marks"
