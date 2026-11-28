"""requirement: SKIN-XDJXZ

if panel.json drifts from build_xdj_xz_panel.py output then broken
if panel.reference.json drifts from the builder's pixel table then broken
if the reference is not measured, or a px box does not convert to its recorded mm within tolerance then broken
if the shipped pair fails control_position_error thresholds, or scores exactly zero then broken
if the layout breaks a left/right or above/below neighbour order from the reference then broken
if the right deck is not the left deck translated with the same ids and sizes then broken
if a panel wire is neither a binding nor a hint of XDJ_XZ_MAP in the engine export then broken
if contrast_check fails the practice-xdj-xz manifest then broken
if GET /api/v1/practice/devices does not list xdj-xz, or serves fewer controls than the panel then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_xdj_xz_panel.py"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "xdj-xz"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-xdj-xz" / "skin.json"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_xdj_xz_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


# ----------------------------------------------------------------- builder pins


def test_panel_json_matches_builder() -> None:
    builder = _load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()


def test_reference_json_matches_builder() -> None:
    builder = _load_builder()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


# ----------------------------------------------------------------- measurement


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64
    assert len(trace["source_image_sha256"]) == 64
    assert trace["repeat_spread_mm"] > 0
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    tol = 0.06
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        assert abs(row["x"] - x_mm) <= tol, row["id"]
        assert abs(row["y"] - y_mm) <= tol, row["id"]
        assert abs(row["w"] - w_mm) <= tol, row["id"]
        assert abs(row["h"] - h_mm) <= tol, row["id"]


def test_shipped_pair_passes_position_check(capsys) -> None:  # type: ignore[no-untyped-def]
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == 156
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 200
    assert ("d1-in-cue", "d1-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch3-trim", "ch1-trim") in lr
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_right_deck_is_a_translation_of_the_left() -> None:
    by_id = {c["id"]: c for c in _panel()["controls"]}
    left = sorted(k for k in by_id if k.startswith("d1-"))
    right = sorted(k for k in by_id if k.startswith("d2-"))
    assert [k[3:] for k in left] == [k[3:] for k in right]
    # One translation for every control, up to the 0.5 mm centre grid the renderer form uses.
    dx = sorted(round(by_id["d2-" + k[3:]]["x"] - by_id[k]["x"], 1) for k in left)
    assert dx[0] > 500 and dx[-1] - dx[0] <= 0.5, (dx[0], dx[-1])
    for k in left:
        r = by_id["d2-" + k[3:]]
        assert (r["y"], r["w"], r["h"]) == (by_id[k]["y"], by_id[k]["w"], by_id[k]["h"]), k
    jog = by_id["d1-jog"]
    assert abs(jog["w"] - jog["h"]) <= 2, "the jog is round on the hardware"


def test_negative_control_moved_play_pause_fails(tmp_path: Path) -> None:
    cand = copy.deepcopy(_panel())
    next(r for r in cand["controls"] if r["id"] == "d1-play-pause")["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand), encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    assert control_position_error.measure(cand, _reference()).worst[0][0] == "d1-play-pause"


# ----------------------------------------------------------------- wires and skin


def test_every_wire_is_bound_or_hinted_by_the_map() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    maps = [m for m in export["maps"] if m["nameMatch"] == "XDJ-XZ"]
    assert len(maps) == 1
    known = {(s["ch"], s["kind"], s["id"]) for s in (b["source"] for b in maps[0]["bindings"])}
    known |= {(s["ch"], s["kind"], s["id"]) for s in (h["source"] for h in maps[0].get("hints", []))}
    panel = _panel()
    assert panel["device_map"] == "XDJ_XZ_MAP"
    for c in panel["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is not None:
                assert (wire["ch"], wire["kind"], wire["id"]) in known, (c["id"], wire)


def test_shipped_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_route_serves_xdj_xz() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "xdj-xz" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/xdj-xz")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == 156
