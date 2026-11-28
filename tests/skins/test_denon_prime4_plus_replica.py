"""requirement: SKIN-10487 (Denon DJ PRIME 4+ practice replica, epic #9366, ADR-0137)

if panel.json or panel.reference.json drifts from build_denon_prime4_plus_panel.py output then broken
if the shipped PRIME 4+ pair fails control_position_error (PASS, p95 <= 8 px, max <= 15 px) then broken
if the reference is not a measurement (measured true, px per control, calibration, sha256) then broken
if a reference px box does not convert to its recorded mm within tolerance then broken
if the independent raster pass disagrees with the trace by more than repeat_spread_mm then broken
if a 20 mm move of d1-play still passes control_position_error then broken
if panel.json breaks a left-right or above-below neighbour order from the reference then broken
if deck 2 is not deck 1 translated by one x offset then broken
if a panel control lies outside the 728.47 x 496.82 mm panel or an id repeats then broken
if the pair fails the panel layout or reference JSON Schema then broken
if any wire is not a channel-16 placeholder, or two controls share one, then broken
if contrast_check fails the PRIME 4+ practice skin manifest then broken
if GET /api/v1/practice/devices does not list denon-prime4-plus with 170 controls then broken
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
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_denon_prime4_plus_panel.py"
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "denon-prime4-plus"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-denon-prime4-plus" / "skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
CONTROL_COUNT = 170
PLACEHOLDER_CH = 16


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_denon_prime4_plus_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


# ----------------------------------------------------------------- builder drift


def test_panel_pair_matches_builder() -> None:
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


# ----------------------------------------------------------------- position error


def test_shipped_measured_pair_passes(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_pdf_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert trace["repeat_spread_mm"] > 0
    assert len(trace["repeat_pass"]) >= 3
    assert trace["mm_per_px"]["x"] > 0 and trace["mm_per_px"]["y"] > 0
    assert "no published MIDI" in trace["midi"]
    for b in ref["controls"]:
        assert b["px"] is not None
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]


def test_repeat_pass_is_within_recorded_spread() -> None:
    ref = _reference()
    trace = ref["trace"]
    by_id = {c["id"]: c for c in ref["controls"]}
    for cid, px in trace["repeat_pass"].items():
        x, y, w, h = _mm_from_px_row(px, trace)
        first = by_id[cid]
        dx = (x + w / 2) - (first["x"] + first["w"] / 2)
        dy = (y + h / 2) - (first["y"] + first["h"] / 2)
        assert abs(dx) <= trace["repeat_spread_mm"] + 1e-6, cid
        assert abs(dy) <= trace["repeat_spread_mm"] + 1e-6, cid


def test_negative_control_moved_play_fails(tmp_path: Path, capsys) -> None:
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play" in out
    assert control_position_error.measure(cand, _reference()).worst[0][0] == "d1-play"


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-loop-in", "d1-loop-out") in lr
    assert ("d1-cue", "d1-play") in ab
    assert ("ch3-level", "ch1-level") in lr  # physical strip order 3 1 2 4
    assert ("load-1", "load-2") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-in" in v and "d1-loop-out" in v for v in _order_violations(swapped, (lr, ab)))


def test_deck_2_is_deck_1_translated() -> None:
    ref = _reference()
    by_id = {c["id"]: c for c in ref["controls"]}
    rename = {"d1-deck-1": "d2-deck-2", "d1-deck-3": "d2-deck-4"}
    offsets = []
    for cid, c in by_id.items():
        if not cid.startswith("d1-"):
            continue
        twin = by_id[rename.get(cid, "d2-" + cid[3:])]
        # Deck 2 boxes are independent paths of the figure, so a 1 px (0.3 mm) difference is allowed.
        for key in ("y", "w", "h"):
            assert abs(twin[key] - c[key]) <= 0.6, (cid, key, twin[key], c[key])
        offsets.append(twin["x"] - c["x"])
    assert len(offsets) == 38
    assert max(offsets) - min(offsets) <= 0.6, (min(offsets), max(offsets))
    assert 487.0 <= sum(offsets) / len(offsets) <= 488.5  # 1730.2 px at 0.28192 mm/px


# ----------------------------------------------------------------- layout file


def test_layout_geometry_and_ids() -> None:
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (728.47, 496.82)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "DENON_PRIME4_PLUS_MAP"
    assert "measured" not in doc


def test_wires_are_unique_channel_16_placeholders() -> None:
    doc = _panel()
    seen = set()
    for c in doc["controls"]:
        wire = (c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"])
        assert wire[0] == PLACEHOLDER_CH, c["id"]
        assert wire[1] == ("note" if c["type"] in {"button", "pad"} else "cc"), c["id"]
        assert wire not in seen, c["id"]
        seen.add(wire)
        assert c["shift_midi"] is None, c["id"]
    assert "no MIDI message list" in doc["sources"]["wire"]


def test_files_validate_against_schemas() -> None:
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())


# ----------------------------------------------------------------- contrast


def test_shipped_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


# ----------------------------------------------------------------- route


def test_route_lists_and_serves_device(client: TestClient) -> None:
    assert "denon-prime4-plus" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/denon-prime4-plus")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
