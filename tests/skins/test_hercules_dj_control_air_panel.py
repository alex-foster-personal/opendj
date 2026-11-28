"""requirement: SKIN-16849 (Hercules DJ Control AIR practice replica)

[if] panel or reference drifts from the builder [then] broken, [else stop].
[if] control_position_error fails PASS on the shipped pair [then] broken, [else stop].
[if] contrast_check fails the practice skin [then] broken, [else stop].
[if] a panel or pad-layer wire is not bound or hinted by HERCULES_DJ_CONTROL_AIR_MAP [then] broken, [else stop].
[if] GET /api/v1/practice/devices/hercules-dj-control-air is not 200 with 52 controls [then] broken, [else stop].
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
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-dj-control-air"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_hercules_dj_control_air_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / "practice-hercules-dj-control-air" / "skin.json"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
CONTROL_COUNT = 52
NAME_MATCH = "DJ ?Control ?AIR(?:$|[^+\\w\\s]|\\s+[^S+\\s]|\\s+$)"

pytestmark = pytest.mark.requirement("SKIN-16849")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_dj_control_air_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text())["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(w: dict) -> tuple[int, str, int]:
    return (w["ch"], w["kind"], w["id"])


def _iter_wires(panel_doc: dict) -> list[tuple[str, dict]]:
    out: list[tuple[str, dict]] = []
    for c in panel_doc["controls"]:
        for field in ("midi", "shift_midi"):
            wire = c.get(field)
            if wire is not None:
                out.append((c["id"], wire))
        for layer in (c.get("pad_layers") or {}).values():
            for field in ("midi", "shift_midi"):
                wire = layer.get(field)
                if wire is not None:
                    out.append((c["id"], wire))
    return out


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from build_hercules_dj_control_air_panel.py [then] broken, [else stop]."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error does not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15 and report.max_px > 0


def test_reference_is_a_measurement() -> None:
    """[if] reference lacks measured trace metadata [then] broken, [else stop]."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 350.0, "d": 220.0}
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_pass"]) >= 3
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_negative_control_moved_play_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20mm play shift still PASSes position error [then] broken, [else stop]."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-toggle")
    row["x"] += 20.0
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    assert "d1-play-toggle" in capsys.readouterr().out


def test_relative_order_matches_reference() -> None:
    """[if] shipped layout breaks reference neighbour order [then] broken, [else stop]."""
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 12
    viol = _order_violations(_panel(), (lr, ab))
    assert not viol, viol


def test_pair_validates_against_schemas() -> None:
    """[if] panel JSON fails deck-diagrams schema [then] broken, [else stop]."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    panel_doc, ref = _panel(), _reference()
    jsonschema.Draft202012Validator(panel_schema).validate(panel_doc)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    ids = [c["id"] for c in panel_doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    for c in panel_doc["controls"]:
        assert c["fig"] and c["label"] and c["does"], c["id"]


def test_every_wire_is_bound_or_hinted_by_the_export() -> None:
    """[if] a midi or pad-layer wire is not in the exported map [then] broken, [else stop]."""
    dmap = _export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    for cid, wire in _iter_wires(_panel()):
        key = _wire_key(wire)
        assert key in bound or key in hinted, f"{cid} wire {key} is neither bound nor hinted"


def test_no_control_claims_a_wire_twice_and_no_shift_layer() -> None:
    """[if] two controls share a wire or any shift_midi is set on the SHIFT-less AIR [then] broken, [else stop]."""
    keys = [_wire_key(c["midi"]) for c in _panel()["controls"] if c["midi"] is not None]
    assert len(keys) == len(set(keys))
    assert all(c["shift_midi"] is None for c in _panel()["controls"])


def test_pad_layers_resolve_to_the_chart_notes() -> None:
    """[if] pad layers miss LOOPS (bound) or EFFECTS / SAMPLE (hinted) notes [then] broken, [else stop]."""
    dmap = _export()
    bound = {_wire_key(b["source"]) for b in dmap["bindings"]}
    hinted = {_wire_key(h["source"]) for h in dmap.get("hints", [])}
    bases = {1: (0x09, 0x01, 0x05), 2: (0x1F, 0x17, 0x1B)}
    panel = _panel()
    for deck, (loop, effect, sample) in bases.items():
        assert panel["pad_layer_groups"][f"d{deck}"]["default_mode"] == "beat_loop"
        for pad in range(1, 5):
            control = next(c for c in panel["controls"] if c["id"] == f"d{deck}-pad-{pad}")
            layers = control["pad_layers"]
            assert set(layers) == {"beat_loop", "instant_fx", "sampler"}
            assert layers["beat_loop"]["midi"]["id"] == loop + pad - 1
            assert layers["instant_fx"]["midi"]["id"] == effect + pad - 1
            assert layers["sampler"]["midi"]["id"] == sample + pad - 1
            assert _wire_key(layers["beat_loop"]["midi"]) in bound
            assert _wire_key(layers["instant_fx"]["midi"]) in hinted
            assert _wire_key(layers["sampler"]["midi"]) in hinted


def test_practice_skin_manifest_meets_aa() -> None:
    """[if] practice skin contrast_check fails WCAG AA [then] broken, [else stop]."""
    manifest = json.loads(SKIN.read_text())
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_device() -> None:
    """[if] GET practice device is not 200 with 52 controls [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    devices = client.get("/api/v1/practice/devices").json()["devices"]
    assert "hercules-dj-control-air" in devices
    r = client.get("/api/v1/practice/devices/hercules-dj-control-air")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT
