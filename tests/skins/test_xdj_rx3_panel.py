"""requirement: SKIN-10482, SKIN-9407, SKIN-9403

if tools/deck-diagrams/devices/xdj-rx3/panel.json drifts from build_xdj_rx3_panel.py output then broken
if the XDJ-RX3 panel or its reference fails the panel layout or reference JSON Schema then broken
if the shipped XDJ-RX3 panel and measured reference fail control_position_error thresholds then broken
if the XDJ-RX3 reference claims measured without a px box per control, or its px boxes do not convert to the recorded mm then broken
if the XDJ-RX3 layout breaks left-right or above-below order from the reference then broken
if a 20 mm shift of d1-play-pause still passes control_position_error then broken
if every XDJ-RX3 panel wire is not a binding or a hint of XDJ_RX3_MAP in the committed export then broken
if the xdj-rx3 scaffold does not print one control per XDJ_RX3_MAP binding then broken
if GET /api/v1/practice/devices does not list xdj-rx3, or serve its 119 controls then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import jsonschema
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server.routes import practice
from scripts.skins import contrast_check, control_position_error

ROOT = Path(__file__).resolve().parents[2]
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "xdj-rx3"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_xdj_rx3_panel.py"
SCAFFOLDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "new_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-xdj-rx3" / "skin.json"
CONTROL_COUNT = 119


def _load_by_path(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _centres_mm(doc: dict) -> dict[str, tuple[float, float]]:
    return {c["id"]: (c["x"] + c["w"] / 2, c["y"] + c["h"] / 2) for c in doc["controls"]}


def _overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return not (a1 < b0 or b1 < a0)


def _neighbour_pairs(doc: dict) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    by_id = {c["id"]: c for c in doc["controls"]}
    ids = list(by_id)
    lr: list[tuple[str, str]] = []
    ab: list[tuple[str, str]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            ca, cb = by_id[ids[i]], by_id[ids[j]]
            cxa, cya = ca["x"] + ca["w"] / 2, ca["y"] + ca["h"] / 2
            cxb, cyb = cb["x"] + cb["w"] / 2, cb["y"] + cb["h"] / 2
            if _overlap(ca["y"], ca["y"] + ca["h"], cb["y"], cb["y"] + cb["h"]) and abs(cxa - cxb) >= 5.0:
                lr.append((ids[i], ids[j]) if cxa < cxb else (ids[j], ids[i]))
            if _overlap(ca["x"], ca["x"] + ca["w"], cb["x"], cb["x"] + cb["w"]) and abs(cya - cyb) >= 5.0:
                ab.append((ids[i], ids[j]) if cya < cyb else (ids[j], ids[i]))
    return lr, ab


def _order_violations(candidate: dict, pairs: tuple[list[tuple[str, str]], list[tuple[str, str]]]) -> list[str]:
    lr, ab = pairs
    cen = _centres_mm(candidate)
    out = [f"lr {a} {b}" for a, b in lr if cen[a][0] >= cen[b][0]]
    out += [f"ab {a} {b}" for a, b in ab if cen[a][1] >= cen[b][1]]
    return out


# ----------------------------------------------------------------- builder and schemas


def test_panel_json_matches_builder() -> None:
    builder = _load_by_path("build_xdj_rx3_panel", BUILDER)
    assert json.loads(json.dumps(builder.build())) == _panel()


def test_shipped_files_validate_against_schemas() -> None:
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(panel_schema).validate(_panel())
    jsonschema.Draft202012Validator(ref_schema).validate(_reference())
    doc = _panel()
    assert doc["device"] == "xdj-rx3" and doc["device_map"] == "XDJ_RX3_MAP"
    assert "measured" not in doc, "panel.json carries no measured flag once traced (checklist step 3)"
    ids = [c["id"] for c in doc["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    w, d = doc["panel"]["w"], doc["panel"]["d"]
    for c in doc["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0 and c["x"] + c["w"] <= w and c["y"] + c["h"] <= d, c["id"]


# ----------------------------------------------------------------- position error


def test_shipped_measured_pair_passes(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    report = control_position_error.measure(_panel(), _reference())
    assert report.verdict == "PASS", report
    assert report.matched == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0, "a copy of the layout is not a measurement"


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["source_image_sha256"]) == 64
    assert trace["repeat_spread_mm"] > 0
    px_meta, sx, sy = trace["panel_px"], float(trace["mm_per_px"]["x"]), float(trace["mm_per_px"]["y"])
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert abs(row["x"] - (x0 - px_meta["x0"]) * sx) <= 0.06, row["id"]
        assert abs(row["y"] - (y0 - px_meta["y0"]) * sy) <= 0.06, row["id"]
        assert abs(row["w"] - (x1 - x0 + 1) * sx) <= 0.06, row["id"]
        assert abs(row["h"] - (y1 - y0 + 1) * sy) <= 0.06, row["id"]


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "d1-play-pause")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand), encoding="utf-8")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "d1-play-pause" in out


def test_relative_order_matches_reference() -> None:
    lr, ab = _neighbour_pairs(_reference())
    assert len(lr) + len(ab) >= 100
    assert ("d1-loop-in", "d1-loop-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch1-trim", "ch2-trim") in lr
    shipped = _panel()
    assert not _order_violations(shipped, (lr, ab))
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-in" in v for v in _order_violations(swapped, (lr, ab)))


# ----------------------------------------------------------------- wires, scaffold, route, skin


def test_every_wire_is_bound_or_hinted_in_the_export() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    rx3 = next(m for m in export["maps"] if m["nameMatch"] == "XDJ-RX3")
    known = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in rx3["bindings"]}
    known |= {(h["source"]["ch"], h["source"]["kind"], h["source"]["id"]) for h in rx3.get("hints", [])}
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            assert (wire["ch"], wire["kind"], wire["id"]) in known, f"{c['id']} sends {wire}"


def test_scaffold_dry_run_counts_bindings() -> None:
    r = subprocess.run(
        [sys.executable, str(SCAFFOLDER), "xdj-rx3", "--dry-run"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    panel = json.loads(r.stdout)
    export = json.loads(DEVICE_MAPS.read_text())
    rx3 = next(m for m in export["maps"] if m["nameMatch"] == "XDJ-RX3")
    assert len(panel["controls"]) == len(rx3["bindings"]) == 138
    assert panel["measured"] is False


@pytest.fixture()
def client() -> TestClient:
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    return TestClient(app)


def test_route_lists_and_serves_xdj_rx3(client: TestClient) -> None:
    assert "xdj-rx3" in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get("/api/v1/practice/devices/xdj-rx3")
    assert r.status_code == 200
    assert len(r.json()["controls"]) == CONTROL_COUNT


def test_shipped_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows
