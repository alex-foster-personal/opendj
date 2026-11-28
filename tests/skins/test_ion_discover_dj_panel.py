"""requirement: SKIN-16947

[if] position error exceeds p95 8 px or max 15 px [then] fail, [else stop].
[if] reference pixels do not convert to measured millimetres [then] fail, [else stop].
[if] repeat spread is zero or above 1 mm [then] fail, [else stop].
[if] the generated panel pair drifts from its builder [then] fail, [else stop].
[if] any control has a non-null MIDI wire [then] fail, [else stop].
[if] either panel fails its JSON Schema [then] fail, [else stop].
[if] neighbour order differs from the reference [then] fail, [else stop].
[if] moving l-play 20 mm still passes position error [then] fail, [else stop].
[if] skin contrast or manifest identity is wrong [then] fail, [else stop].
[if] the practice API cannot list or serve this device [then] fail, [else stop].
[if] transport descriptions differ from the matching manual sections [then] fail, [else stop].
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

pytestmark = pytest.mark.requirement("SKIN-16947")

ROOT = Path(__file__).resolve().parents[2]
DEVICE = "ion-discover-dj"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / DEVICE
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_ion_discover_dj_panel.py"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
SKIN = ROOT / "data" / "skins" / f"practice-{DEVICE}" / "skin.json"
CONTROL_COUNT = 26


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_ion_discover_dj_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text(encoding="utf-8"))


def _reference() -> dict:
    return json.loads(REFERENCE.read_text(encoding="utf-8"))


# ----------------------------------------------------------------- position


def test_shipped_measured_pair_passes(capsys) -> None:
    """The shipped pair passes control_position_error (p95 at most 8 px, max at most 15 px at 1000 px)."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == CONTROL_COUNT
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0, "a layout identical to its reference proves nothing"


def test_reference_is_a_measurement() -> None:
    """The reference is measured, has a px box per control and each box converts to its mm row."""
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"] == {"w": 304.8, "d": 135.5}
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel_doc["controls"]]
    trace = ref["trace"]
    assert len(trace["source_pdf_sha256"]) == 64 and len(trace["panel_size_page_sha256"]) == 64
    w_px, h_px = trace["image_px"]
    box = trace["panel_px"]
    assert 0 <= box["x0"] < box["x1"] < w_px and 0 <= box["y0"] < box["y1"] < h_px
    assert 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(trace["repeat_controls"]) >= 10
    for row in ref["controls"]:
        x0, y0, x1, y1 = row["px"]
        assert box["x0"] <= x0 < x1 <= box["x1"] and box["y0"] <= y0 < y1 <= box["y1"], row["id"]
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        for got, want in ((row["x"], x_mm), (row["y"], y_mm), (row["w"], w_mm), (row["h"], h_mm)):
            assert abs(got - want) <= 0.06, row["id"]


def test_jogs_and_knobs_are_square_in_the_reference() -> None:
    """Jog rims, knob caps and round keys are as wide as they are deep (the drawing is isotropic)."""
    by_id = {c["id"]: c for c in _reference()["controls"]}
    for cid in ("l-jog", "r-jog", "l-treble", "r-volume", "master-volume", "browse", "load-a", "scratch"):
        c = by_id[cid]
        assert abs(c["w"] - c["h"]) <= 1.0, (cid, c["w"], c["h"])
    assert 95 <= by_id["l-jog"]["w"] <= 100, "jog rim about 98 mm across at the 304.8 mm width"


def test_relative_order_matches_reference() -> None:
    """Left-right and above-below neighbour order of the layout matches the reference; a swap is caught."""
    lr, ab = _neighbour_pairs(_reference())
    assert ("load-a", "load-b") in lr
    assert ("l-sync", "l-rev") in ab and ("l-cue", "l-play") in ab
    assert ("l-play", "r-play") in lr
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "load-a")
    b = next(r for r in swapped["controls"] if r["id"] == "load-b")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("load-a" in v and "load-b" in v for v in _order_violations(swapped, (lr, ab)))


def test_negative_control_moved_play_fails(tmp_path: Path, capsys) -> None:
    """Moving l-play 20 mm to the right fails control_position_error and names the control."""
    cand = _panel()
    row = next(r for r in cand["controls"] if r["id"] == "l-play")
    row["x"] += 20.0
    cand_path = tmp_path / "panel.json"
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8", newline="\n")
    assert control_position_error.main([str(cand_path), str(REFERENCE)]) == 1
    out = capsys.readouterr().out
    assert "[FAIL]" in out and "l-play" in out


# ----------------------------------------------------------------- data integrity


def test_builder_pin() -> None:
    """The committed panel pair equals the builder's output, and the repeat spread matches."""
    builder = load_builder()
    assert json.loads(json.dumps(builder.build())) == _panel()
    assert json.loads(json.dumps(builder.build_reference())) == _reference()
    assert builder.repeat_spread_mm() == _reference()["trace"]["repeat_spread_mm"]


def test_pair_validates_against_schemas() -> None:
    """Both files validate against their JSON Schemas and every control lies inside the panel."""
    panel_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text(encoding="utf-8"))
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text(encoding="utf-8"))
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


def test_no_wire_is_invented() -> None:
    """ION published no MIDI chart: every control's midi and shift_midi is null."""
    panel_doc = _panel()
    assert panel_doc["device_map"] == "ION_DISCOVER_DJ_MAP"
    for c in panel_doc["controls"]:
        assert "midi" in c and c["midi"] is None, c["id"]
        assert c["shift_midi"] is None, c["id"]
    assert "null" in panel_doc["sources"]["wire"]


def test_transport_descriptions_follow_the_matching_manual_sections() -> None:
    """PDF pages 6 and 8 match the drawing; the English transport list on page 4 does not."""
    by_id = {c["id"]: c for c in _panel()["controls"]}
    expected = {
        "play": ("4", "PLAY/PAUSE", "Start or pause playback; pausing sets the cue point"),
        "cue": ("5", "CUE", "Return to the cue point and pause; hold to play, release to return and pause"),
        "rev": ("6", "REV", "Reverse the direction of playback"),
    }
    for side, deck in (("l", "left"), ("r", "right")):
        for tail, (fig, label, does) in expected.items():
            control = by_id[f"{side}-{tail}"]
            assert (control["fig"], control["label"]) == (fig, label)
            assert control["does"] == f"{does} ({deck} deck)"


def test_two_decks_mirror_about_the_centre() -> None:
    """Each right-deck control sits at the mirror of its left twin about the panel centre line."""
    by_id = {c["id"]: c for c in _panel()["controls"]}
    w = _panel()["panel"]["w"]
    for tail in ("jog", "sync", "play", "treble", "volume", "pitch-minus"):
        left, right = by_id[f"l-{tail}"], by_id[f"r-{tail}"]
        assert abs((left["x"] + left["w"] / 2) + (right["x"] + right["w"] / 2) - w) <= 3.0, tail
        assert left["y"] == right["y"], tail


# ----------------------------------------------------------------- contrast and route


def test_practice_skin_manifest_meets_aa() -> None:
    """The practice skin names this layout and map, carries the clean-room note and meets WCAG AA."""
    manifest = json.loads(SKIN.read_text(encoding="utf-8"))
    assert manifest["controls"]["device_layout"] == f"tools/deck-diagrams/devices/{DEVICE}/panel.json"
    assert manifest["controls"]["device_map"] == "ION_DISCOVER_DJ_MAP"
    assert manifest["inspired_by_note"] == "works with Ion Discover DJ MIDI; schematic replica, no vendor marks"
    assert contrast_check.main([str(SKIN)]) == 0
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


def test_route_lists_and_serves_the_device() -> None:
    """GET /api/v1/practice/devices lists ion-discover-dj and its layout route answers 200."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert DEVICE in client.get("/api/v1/practice/devices").json()["devices"]
    r = client.get(f"/api/v1/practice/devices/{DEVICE}")
    assert r.status_code == 200
    doc = r.json()
    assert doc["format"] == "opendj-panel-layout/1" and len(doc["controls"]) == CONTROL_COUNT
