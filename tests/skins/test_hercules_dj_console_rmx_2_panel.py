"""requirement: SKIN-13488 (Hercules DJ Console RMX 2 practice replica, ADR-0137)

[if] the RMX 2 practice panel, skin, or route regress [then] broken, [else stop].
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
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
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_hercules_dj_console_rmx_2_panel.py"
DEVICE = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-dj-console-rmx-2"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-hercules-dj-console-rmx-2" / "skin.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 37
NAME_MATCH = r"DJ\s*Console\s*RMX\s*2"

pytestmark = pytest.mark.requirement("SKIN-13488")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_dj_console_rmx_2_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _rmx2_export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1, "RMX 2 must be exported exactly once"
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_hercules_dj_console_rmx_2_panel.py [then] broken, [else stop]."""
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
    assert len(trace.get("repeat_pass", {})) >= 3
    assert trace["mm_per_px"]["x"] > 0 and trace["mm_per_px"]["y"] > 0
    for b in ref["controls"]:
        assert b["px"] is not None
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= 0.06, b["id"]
        assert abs(b["y"] - y_mm) <= 0.06, b["id"]
        assert abs(b["w"] - w_mm) <= 0.06, b["id"]
        assert abs(b["h"] - h_mm) <= 0.06, b["id"]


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
    assert len(lr) + len(ab) >= 15
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-play-toggle")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-cue")
    a["x"], b["x"] = b["x"], a["x"]
    assert _order_violations(swapped, (lr, ab))


def test_layout_geometry_and_ids() -> None:
    """[if] a control escapes 350x250mm or ids repeat [then] broken, [else stop]."""
    doc = _panel()
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    assert (w, d) == (350.0, 250.0)
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]
    assert doc["device_map"] == "HERCULES_DJ_CONSOLE_RMX_2_MAP"
    assert "measured" not in doc and "scaffold" not in doc


def test_files_validate_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())


def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """[if] a panel wire is absent from HERCULES_DJ_CONSOLE_RMX_2_MAP [then] broken, [else stop]."""
    dmap = _rmx2_export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for c in _panel()["controls"]:
        for wire in (c["midi"], c.get("shift_midi")):
            if wire is None:
                continue
            key = _wire_key(wire)
            assert key in bound or key in hinted, f"{c['id']} wire {key} not in map"
    carried = Counter(_wire_key(c["midi"]) for c in _panel()["controls"])
    assert max(carried.values()) == 1


def test_shipped_skin_meets_aa() -> None:
    """[if] practice skin contrast_check fails WCAG AA [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_device(client: TestClient) -> None:
    """[if] GET practice device is not 200 with 37 controls [then] broken, [else stop]."""
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert "hercules-dj-console-rmx-2" in devices
    r = client.get("/api/v1/practice/devices/hercules-dj-console-rmx-2")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT


def test_tree_carries_no_vendor_logo_assets() -> None:
    """[if] the replica tree gains a logo, wordmark or photo [then] broken, [else stop]."""
    for path in (DEVICE, SKIN.parent):
        for p in path.rglob("*"):
            if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}:
                pytest.fail(f"unexpected image in replica tree: {p.relative_to(ROOT)}")
