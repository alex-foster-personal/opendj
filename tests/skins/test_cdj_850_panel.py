"""requirement: SKIN-13450

if panel.json drifts from build_cdj_850_panel.py output then broken
if the reference is not measured, or a px box does not convert to its recorded mm within tolerance then broken
if the shipped pair fails control_position_error thresholds, or scores exactly zero then broken
if a panel wire is neither a binding nor a hint of CDJ850_MAP in the engine export then broken
if contrast_check fails the practice-cdj-850 manifest then broken
if GET /api/v1/practice/devices/cdj-850 does not answer 200 then broken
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
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_cdj_850_panel.py"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "cdj-850"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-cdj-850" / "skin.json"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROLS = 34


def _load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_cdj_850_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def test_panel_json_matches_builder() -> None:
    builder = _load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()


def test_reference_json_matches_builder() -> None:
    builder = _load_builder()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 305.0, "d": 364.4}
    trace = ref["trace"]
    assert trace["source_pdf_sha256"] == "926a684d440dbc803aa0d088164848b121ac41ffdbe4178190b6a0712c31438a"
    assert trace["repeat_spread_mm"] > 0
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
    assert report.matched == len(_panel()["controls"]) == CONTROLS
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 25
    assert ("loop-in", "loop-out") in lr
    assert ("cue", "play-pause") in ab
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_negative_control_moved_play_pause_fails(tmp_path: Path) -> None:
    cand = copy.deepcopy(_panel())
    next(r for r in cand["controls"] if r["id"] == "play-pause")["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand), encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    assert control_position_error.measure(cand, _reference()).worst[0][0] == "play-pause"


def test_every_wire_is_bound_or_hinted_by_the_map() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    maps = [m for m in export["maps"] if m["nameMatch"] == "CDJ-850"]
    assert len(maps) == 1
    known = {(s["ch"], s["kind"], s["id"]) for s in (b["source"] for b in maps[0]["bindings"])}
    known |= {(s["ch"], s["kind"], s["id"]) for s in (h["source"] for h in maps[0].get("hints", []))}
    panel = _panel()
    assert panel["device_map"] == "CDJ850_MAP"
    for c in panel["controls"]:
        assert c["shift_midi"] is None
        wire = c["midi"]
        assert wire["ch"] == 1, c["id"]
        assert (wire["ch"], wire["kind"], wire["id"]) in known, (c["id"], wire)


def test_shipped_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_route_serves_cdj_850() -> None:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "cdj-850" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/cdj-850")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROLS
