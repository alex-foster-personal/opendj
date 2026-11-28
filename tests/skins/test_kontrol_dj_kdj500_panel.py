"""requirement: SKIN-13511

[if] KDJ500 practice replica panel, skin or route regresses [then] broken, [else stop].
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import (
    _mm_from_px_row,
    _neighbour_pairs,
    _order_violations,
)

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_kontrol_dj_kdj500_panel.py"
DEVICE = ROOT / "tools/deck-diagrams/devices/kontrol-dj-kdj500"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data/skins/practice-kontrol-dj-kdj500/skin.json"
SCHEMA_DIR = ROOT / "tools/deck-diagrams/schema"
DEVICE_MAPS = ROOT / "apps/audio-engine/maps/device-maps.json"
CONTROL_COUNT = 33

pytestmark = pytest.mark.requirement("SKIN-13511")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_kontrol_dj_kdj500_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _map_keys() -> set[str]:
    payload = json.loads(DEVICE_MAPS.read_text())
    kdj = next(m for m in payload["maps"] if m.get("nameMatch") == "Kontrol Dj")
    keys = set()
    for b in kdj["bindings"]:
        s = b["source"]
        keys.add(f"{s['ch']}:{s['kind']}:{s['id']}")
    for h in kdj.get("hints", []):
        s = h["source"]
        keys.add(f"{s['ch']}:{s['kind']}:{s['id']}")
    return keys


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_kontrol_dj_kdj500_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error does not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    """[if] p95 or max px exceed 8 or 15 at 1000px [then] broken, [else stop]."""
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_pdf_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert trace["repeat_spread_mm"] > 0
    assert len(trace["repeat_pass"]) >= 3
    builder = load_builder()
    raw_by_id = {c.id: c for c in builder._controls_raw()}

    def _layout_px(c):
        return [
            builder.PLATE_PX["x0"] + round(c.x / builder.MM_PER_PX_X),
            builder.PLATE_PX["y0"] + round(c.y / builder.MM_PER_PX_Y),
            builder.PLATE_PX["x0"] + round((c.x + c.w) / builder.MM_PER_PX_X) - 1,
            builder.PLATE_PX["y0"] + round((c.y + c.h) / builder.MM_PER_PX_Y) - 1,
        ]

    for b in ref["controls"]:
        assert b["px"] is not None
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]
        cid = b["id"]
        if cid.startswith(("d2-", "ch2-")):
            assert b["px"] != _layout_px(raw_by_id[cid]), cid


def test_mirror_layout_displacement_fails_geometry(tmp_path: Path, capsys) -> None:
    """[if] +20mm _mirror_control still PASSes position error [then] broken, [else stop]."""
    builder = load_builder()
    original = builder._mirror_control

    def _bump(c):
        m = original(c)
        return replace(m, x=round(m.x + 20.0, 1))

    builder._mirror_control = _bump
    try:
        cand = json.loads(json.dumps(builder.build()))
        ref = json.loads(json.dumps(builder.build_reference()))
        assert ref == json.loads(json.dumps(load_builder().build_reference()))
        cand_path = tmp_path / "panel.json"
        ref_path = tmp_path / "panel.reference.json"
        cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
        ref_path.write_text(json.dumps(ref, indent=1) + "\n", encoding="utf-8")
        assert control_position_error.main([str(cand_path), str(ref_path)]) == 1
        out = capsys.readouterr().out
        assert "[FAIL]" in out
        assert "d2-" in out or "ch2-" in out
    finally:
        builder._mirror_control = original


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


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 10
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_every_panel_wire_in_map() -> None:
    """[if] a panel midi or shift_midi wire is absent from KONTROL_DJ_KDJ500_MAP [then] broken, [else stop]."""
    keys = _map_keys()
    for c in _panel()["controls"]:
        for wire in (c.get("midi"), c.get("shift_midi")):
            if wire is None:
                continue
            k = f"{wire['ch']}:{wire['kind']}:{wire['id']}"
            assert k in keys, (c["id"], k)


def test_layout_geometry_and_ids() -> None:
    """[if] a control escapes 400x170mm or ids repeat [then] broken, [else stop]."""
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (400.0, 170.0)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "KONTROL_DJ_KDJ500_MAP"
    assert "measured" not in doc


def test_files_validate_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())


def test_shipped_skin_meets_aa() -> None:
    """[if] practice skin contrast_check fails WCAG AA [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_device(client: TestClient) -> None:
    """[if] GET practice device is not 200 with 33 controls [then] broken, [else stop]."""
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert "kontrol-dj-kdj500" in devices
    r = client.get("/api/v1/practice/devices/kontrol-dj-kdj500")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
