"""requirement: SKIN-16850 (Hercules DJ Console Mk2 practice replica, ADR-0137)

[if] the Mk2 practice panel, skin, or route regress [then] broken, [else stop].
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
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-dj-console-mk2"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams/scripts/build_hercules_dj_console_mk2_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-hercules-dj-console-mk2" / "skin.json"
CONTROL_COUNT = 46
NAME_MATCH = "DJ Console\\s*Mk\\s*2\\b"

pytestmark = pytest.mark.requirement("SKIN-16850")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_dj_console_mk2_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _mk2_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error does not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 235.0, "d": 200.0}
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_image_sha256"]) == 64
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 5
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 20
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_negative_control_moved_play_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20mm play shift still PASSes position error [then] broken, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-toggle")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-toggle" in out


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_hercules_dj_console_mk2_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()
    assert builder.repeat_spread_mm() == _reference()["trace"]["repeat_spread_mm"]


def test_pair_validates_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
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
    """[if] a panel wire is not in HERCULES_DJ_CONSOLE_MK2_MAP [then] broken, [else stop]."""
    dmap = _mk2_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    assert not (bound & hinted)
    assert _panel()["device_map"] == "HERCULES_DJ_CONSOLE_MK2_MAP"
    for c in _panel()["controls"]:
        for wire in (c["midi"], c.get("shift_midi")):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} wire {key} missing from map"


def test_practice_skin_manifest_meets_aa() -> None:
    """[if] contrast_check fails the practice skin manifest [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_map"] == "HERCULES_DJ_CONSOLE_MK2_MAP"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_device() -> None:
    """[if] GET /api/v1/practice/devices/hercules-dj-console-mk2 is not 200 [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "hercules-dj-console-mk2" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/hercules-dj-console-mk2")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT


def test_deck_two_mirrors_deck_one() -> None:
    """[if] deck 2 is not a near-mirror of deck 1 about the panel centre [then] broken, [else stop]."""
    by_id = {c["id"]: c for c in _panel()["controls"]}
    for stem in ("jog", "play-toggle", "cue", "sync-toggle", "fx-1", "master-tempo"):
        d1, d2 = by_id[f"d1-{stem}"], by_id[f"d2-{stem}"]
        assert abs(d1["y"] - d2["y"]) <= 2.0 and abs(d1["w"] - d2["w"]) <= 1 and abs(d1["h"] - d2["h"]) <= 1, stem
        mid = 235.0 / 2
        assert abs((d1["x"] + d1["w"] / 2) + (d2["x"] + d2["w"] / 2) - 2 * mid) <= 3.0, stem


def test_new_paths_carry_no_vendor_art() -> None:
    """[if] the Mk2 replica paths gain an image, logo or wordmark file [then] broken, [else stop]."""
    roots = (DEVICE_DIR, SKIN.parent)
    art = [
        p
        for r in roots
        for p in r.rglob("*")
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".pdf"}
    ]
    assert not art, art
    manifest = json.loads(SKIN.read_text())
    assert "Hercules" not in manifest["display_name"] and "Hercules" not in _panel()["display_name"]
