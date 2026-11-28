"""requirement: SKIN-10483

if the shipped omnis-duo panel and measured reference fail control_position_error thresholds then broken
if the omnis-duo reference px boxes do not convert to the recorded mm within tolerance then broken
if a 20 mm shift of omnis-duo d1-play-pause still passes control_position_error then broken
if the omnis-duo panel breaks left-right or above-below order from the reference then broken
if omnis-duo panel.json drifts from build_omnis_duo_panel.py output then broken
if an omnis-duo panel wire is neither bound nor hinted by the exported OMNIS-DUO map then broken
if contrast_check fails the shipped omnis-duo practice skin then broken
if the practice route does not serve the 66 omnis-duo controls then broken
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
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "omnis-duo"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_omnis_duo_panel.py"
SCHEMAS = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / "practice-omnis-duo" / "skin.json"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 66


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_omnis_duo_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


# ----------------------------------------------------------------- position error


def test_shipped_measured_pair_passes_thresholds() -> None:
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.p95_px <= control_position_error.P95_MAX_PX
    assert report.max_px is not None and 0 < report.max_px <= control_position_error.MAX_PX


def test_reference_is_a_measurement() -> None:
    ref = _reference()
    panel = _panel()
    assert ref["measured"] is True
    assert ref["panel"] == panel["panel"]
    assert {c["id"] for c in ref["controls"]} == {c["id"] for c in panel["controls"]}
    trace = ref["trace"]
    assert trace["source_pdf_sha256"].startswith("eb4c914d")
    assert trace["repeat_spread_mm"] > 0
    for row in ref["controls"]:
        x, y, w, h = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x), (row["y"], y), (row["w"], w), (row["h"], h)):
            assert abs(got - want) <= 0.06, (row["id"], got, want)


def test_negative_control_moved_play_pause_fails() -> None:
    panel = _panel()
    moved = copy.deepcopy(panel)
    target = next(c for c in moved["controls"] if c["id"] == "d1-play-pause")
    target["x"] += 20.0
    report = control_position_error.measure(moved, _reference())
    assert report.verdict == "FAIL", report
    assert report.worst[0][0] == "d1-play-pause"


def test_relative_order_matches_reference() -> None:
    ref = _reference()
    pairs = _neighbour_pairs(ref)
    lr, ab = pairs
    assert len(lr) + len(ab) >= 100
    assert ("d1-cue", "d1-pad-1") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert _order_violations(_panel(), pairs) == []
    swapped = copy.deepcopy(_panel())
    by_id = {c["id"]: c for c in swapped["controls"]}
    by_id["d1-beat-jump-rev"]["x"], by_id["d1-beat-jump-fwd"]["x"] = (
        by_id["d1-beat-jump-fwd"]["x"],
        by_id["d1-beat-jump-rev"]["x"],
    )
    assert _order_violations(swapped, pairs)


# ----------------------------------------------------------------- builder and schema


def test_panel_json_matches_builder() -> None:
    built = _load_builder().build()
    assert built == _panel(), "run: uv run python tools/deck-diagrams/scripts/build_omnis_duo_panel.py"
    assert len(built["controls"]) == CONTROL_COUNT  # type: ignore[arg-type]


def test_shipped_files_validate_against_schemas() -> None:
    layout_schema = json.loads((SCHEMAS / "panel-layout.schema.json").read_text())
    reference_schema = json.loads((SCHEMAS / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(layout_schema).validate(_panel())
    jsonschema.Draft202012Validator(reference_schema).validate(_reference())
    panel = _panel()
    ids = [c["id"] for c in panel["controls"]]
    assert len(ids) == len(set(ids))
    for c in panel["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= panel["panel"]["w"] and c["y"] + c["h"] <= panel["panel"]["d"]


def test_every_panel_wire_is_bound_or_hinted_by_the_exported_map() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    maps = [m for m in export["maps"] if m.get("nameMatch") == "OMNIS-DUO"]
    assert len(maps) == 1
    sources = {
        (s["ch"], s["kind"], s["id"])
        for s in [b["source"] for b in maps[0]["bindings"]] + [h["source"] for h in maps[0].get("hints", [])]
    }
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            assert (wire["ch"], wire["kind"], wire["id"]) in sources, (c["id"], wire)


# ----------------------------------------------------------------- contrast and route


def test_contrast_check_passes_shipped_skin() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows, "zero pairs is an error, not a pass"
    assert all(ok for *_, ok in rows), rows


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_route_lists_and_serves_omnis_duo(client: TestClient) -> None:
    assert "omnis-duo" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/omnis-duo")
    assert r.status_code == 200
    doc = r.json()
    assert doc["device_map"] == "OMNIS_DUO_MAP"
    assert len(doc["controls"]) == CONTROL_COUNT
