"""requirement: SKIN-10493

if the RANE FOUR reference is not a measurement (measured true, a px box per control that converts to its mm) then broken
if the RANE FOUR repeat spread is zero (one trace copied) or above 2 mm then broken
if panel.reference.json drifts from build_rane_four_panel.py output then broken
if the RANE FOUR reference fails the panel reference JSON Schema or repeats an id then broken
if the normalised RANE FOUR candidate fails control_position_error thresholds against the reference then broken
if a 20 mm shift of d1-play-pause still passes control_position_error then broken
if the normalised candidate breaks a left-right or above-below neighbour order from the reference then broken
if deck 2 is not deck 1 translated right by about 504 mm then broken
if a rane-four panel.json ships, or the practice route serves rane-four, while no official MIDI list exists then broken
if the research note stops recording that RANE publishes no MIDI list for the FOUR then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import jsonschema
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import control_position_error
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "rane-four"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_rane_four_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
RESEARCH = ROOT / "docs" / "controller" / "research" / "RANE-FOUR-MIDI-Message-List.md"
CONTROL_COUNT = 145
PANEL = {"w": 783.34, "d": 402.34}


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_rane_four_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _candidate() -> dict:
    return json.loads(json.dumps(load_builder().build_layout_candidate()))


# ----------------------------------------------------------------- the measurement


def test_reference_is_a_measurement() -> None:
    ref = _reference()
    assert ref["measured"] is True
    assert ref["panel"] == PANEL
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    w_px, h_px = trace["image_px"]
    box = trace["panel_px"]
    assert 0 <= box["x0"] < box["x1"] < w_px and 0 <= box["y0"] < box["y1"] < h_px
    assert trace["mm_per_px"]["x"] == trace["mm_per_px"]["y"] > 0
    assert abs((box["x1"] - box["x0"] + 1) * trace["mm_per_px"]["x"] - PANEL["w"]) < 0.5
    assert len(ref["controls"]) == CONTROL_COUNT
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] and box["y0"] <= y0 < y1 <= box["y1"], row["id"]
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_repeat_spread_is_a_second_read() -> None:
    trace = _reference()["trace"]
    assert 0 < trace["repeat_spread_mm"] <= 2.0, trace["repeat_spread_mm"]
    assert len(trace["repeat_controls"]) >= 5
    builder = load_builder()
    assert builder.repeat_spread_mm() == trace["repeat_spread_mm"]
    # The repeat is a different read, not a copy of the first table.
    assert any(builder._PX_REPEAT[cid] != builder._PX[cid] for cid in builder._PX_REPEAT)


def test_builder_pin() -> None:
    assert json.loads(json.dumps(load_builder().build_reference())) == _reference()


def test_reference_validates_against_schema() -> None:
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    ref = _reference()
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    ids = [c["id"] for c in ref["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    for c in ref["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0 and c["x"] + c["w"] <= PANEL["w"] and c["y"] + c["h"] <= PANEL["d"], c["id"]


def test_calibration_is_isotropic_and_jog_is_a_platter() -> None:
    by_id = {c["id"]: c for c in _reference()["controls"]}
    for cid in ("d1-slip", "d1-censor", "d1-shift", "d1-play-pause", "d2-play-pause"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 1.0, (cid, c["w"], c["h"])
    for cid in ("d1-jog", "d2-jog"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 1.0, (cid, c["w"], c["h"])
        assert 210 <= c["w"] <= 230, "about the 8 to 8.5 inch platter the guide and product page list"


# ----------------------------------------------------------------- position


def test_normalised_candidate_passes_against_the_reference(tmp_path: Path, capsys) -> None:
    cand = _candidate()
    assert "midi" not in cand["controls"][0] and "device_map" not in cand, "no wires exist for this unit"
    cand_path = tmp_path / "candidate.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(cand, _reference())
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0, "a layout identical to its reference proves nothing"


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    cand = _candidate()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "candidate.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-half-x", "d1-double-x") in lr
    assert ("ch3-fader", "ch1-fader") in lr
    assert ("d1-pad-1", "d1-pad-5") in ab
    assert ("d1-play-pause", "d2-play-pause") in lr
    cand = _candidate()
    viol = _order_violations(cand, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(cand)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-half-x")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-double-x")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-half-x" in v and "d1-double-x" in v for v in _order_violations(swapped, (lr, ab)))


def test_two_decks_are_a_translation_not_a_mirror() -> None:
    by_id = {c["id"]: c for c in _reference()["controls"]}
    shifts = {
        cid: by_id[f"d2-{cid}"]["x"] - by_id[f"d1-{cid}"]["x"]
        for cid in ("jog", "play-pause", "cue", "pitch", "sync", "pad-1", "scroll-load", "stem-split")
    }
    assert all(502 <= dx <= 506 for dx in shifts.values()), shifts


# ----------------------------------------------------------------- the gap this measurement stops at


def test_no_wired_layout_ships_without_a_midi_list() -> None:
    assert not (DEVICE_DIR / "panel.json").exists(), (
        "a rane-four panel.json needs wires from a published list or a capture"
    )
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "rane-four" not in client.get("/api/v1/practice/devices").json()["devices"]
    assert client.get("/api/v1/practice/devices/rane-four").status_code == 404


def test_research_note_records_the_missing_midi_list() -> None:
    text = RESEARCH.read_text(encoding="utf-8")
    assert "publishes no MIDI message list" in text
    trace = _reference()["trace"]
    assert trace["source_pdf_sha256"] in text and trace["source_image_sha256"] in text
    assert trace["provenance"] == RESEARCH.relative_to(ROOT).as_posix()
