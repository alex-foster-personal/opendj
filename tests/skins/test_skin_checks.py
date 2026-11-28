"""requirement: SKIN-8871A, SKIN-8871B, SKIN-8871C, SKIN-9403

if control_position_error passes a layout moved 20 px from its reference then broken
if control_position_error fails an identical layout then broken
if control_position_error reports PASS against a schematic (measured: false) reference then broken
if the shipped panel and measured reference fail control_position_error thresholds then broken
if reference px boxes do not convert to recorded mm within tolerance then broken
if a 20 mm shift of d1-play-pause still passes control_position_error then broken
if panel layout breaks left-right or above-below order from the reference then broken
if contrast_check passes the low-contrast positive control then broken
if contrast_check fails the shipped FLX4 practice skin then broken
if contrast_check treats zero pairs as a pass then broken
if panel.json drifts from build_flx4_panel.py output then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from scripts.skins import contrast_check, control_position_error

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_flx4_panel.py"


def load_builder() -> ModuleType:
    # tools/deck-diagrams is a hyphenated tool dir, not a package, so load by path.
    spec = importlib.util.spec_from_file_location("build_flx4_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(module)
    return module


PANEL = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-flx4" / "panel.json"
REFERENCE = ROOT / "tools" / "deck-diagrams" / "devices" / "ddj-flx4" / "panel.reference.json"
SKIN = ROOT / "data" / "skins" / "practice-ddj-flx4" / "skin.json"
LOW = Path(__file__).parent / "fixtures" / "low-contrast-skin.json"


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _centres_mm(doc: dict) -> dict[str, tuple[float, float]]:
    return {c["id"]: (c["x"] + c["w"] / 2, c["y"] + c["h"] / 2) for c in doc["controls"]}


def _interval_overlap(a0: float, a1: float, b0: float, b1: float) -> bool:
    return not (a1 < b0 or b1 < a0)


def _neighbour_pairs(doc: dict) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return (left_right, above_below) from reference geometry (mm centres and edges)."""
    by_id = {c["id"]: c for c in doc["controls"]}
    ids = list(by_id)
    lr: list[tuple[str, str]] = []
    ab: list[tuple[str, str]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            ca, cb = by_id[a], by_id[b]
            cxa, cya = ca["x"] + ca["w"] / 2, ca["y"] + ca["h"] / 2
            cxb, cyb = cb["x"] + cb["w"] / 2, cb["y"] + cb["h"] / 2
            y_ov = _interval_overlap(ca["y"], ca["y"] + ca["h"], cb["y"], cb["y"] + cb["h"])
            x_ov = _interval_overlap(ca["x"], ca["x"] + ca["w"], cb["x"], cb["x"] + cb["w"])
            if y_ov and abs(cxa - cxb) >= 5.0:
                if cxa < cxb:
                    lr.append((a, b))
                elif cxb < cxa:
                    lr.append((b, a))
            if x_ov and abs(cya - cyb) >= 5.0:
                if cya < cyb:
                    ab.append((a, b))
                elif cyb < cya:
                    ab.append((b, a))
    return lr, ab


def _order_violations(candidate: dict, ref_pairs: tuple[list[tuple[str, str]], list[tuple[str, str]]]) -> list[str]:
    lr, ab = ref_pairs
    cen = _centres_mm(candidate)
    out: list[str] = []
    for left, right in lr:
        if cen[left][0] >= cen[right][0]:
            out.append(f"lr {left} {right}")
    for top, bottom in ab:
        if cen[top][1] >= cen[bottom][1]:
            out.append(f"ab {top} {bottom}")
    return out


def _mm_from_px_row(px: list[int], trace: dict) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = px
    px_meta = trace["panel_px"]
    X0 = px_meta["x0"]
    Y0 = px_meta["y0"]
    sx = float(trace["mm_per_px"]["x"])
    sy = float(trace["mm_per_px"]["y"])
    w_px = x1 - x0 + 1
    h_px = y1 - y0 + 1
    x_mm = (x0 - X0) * sx
    y_mm = (y0 - Y0) * sy
    return x_mm, y_mm, w_px * sx, h_px * sy


# ----------------------------------------------------------------- position error


def test_identical_layout_passes() -> None:
    doc = _panel()
    report = control_position_error.measure(doc, copy.deepcopy(doc))
    assert report.verdict == "PASS", report
    assert report.matched == len(doc["controls"]) == 77


def test_positive_control_moved_control_fails() -> None:
    doc = _panel()
    ref = copy.deepcopy(doc)
    # 20 px at 1000 px plate width, past the 15 px max.
    ref["controls"][0]["x"] += 20 * doc["panel"]["w"] / 1000
    report = control_position_error.measure(doc, ref)
    assert report.verdict == "FAIL", report
    assert report.worst[0][0] == doc["controls"][0]["id"]


def test_missing_reference_row_fails() -> None:
    doc = _panel()
    ref = copy.deepcopy(doc)
    ref["controls"].pop()
    assert control_position_error.measure(doc, ref).verdict == "FAIL"


def test_schematic_reference_is_unknown_not_pass() -> None:
    doc = _panel()
    ref = copy.deepcopy(doc) | {"measured": False}
    assert control_position_error.measure(doc, ref).verdict == "UNKNOWN"


def test_shipped_measured_pair_passes(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_shipped_measured_pair_thresholds_nonzero() -> None:
    doc, ref = _panel(), _reference()
    report = control_position_error.measure(doc, ref)
    assert report.verdict == "PASS", report
    assert report.matched == len(doc["controls"]) == 77
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    panel_doc, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel_doc["panel"]
    trace = ref["trace"]
    panel_ids = [c["id"] for c in panel_doc["controls"]]
    assert [c["id"] for c in ref["controls"]] == panel_ids
    tol = 0.06
    for b in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(b["px"], trace)
        assert abs(b["x"] - x_mm) <= tol
        assert abs(b["y"] - y_mm) <= tol
        assert abs(b["w"] - w_mm) <= tol
        assert abs(b["h"] - h_mm) <= tol


def test_negative_control_moved_play_pause_fails(tmp_path: Path, capsys) -> None:
    panel_doc = _panel()
    cand_path = tmp_path / "panel.json"
    cand = copy.deepcopy(panel_doc)
    for row in cand["controls"]:
        if row["id"] == "d1-play-pause":
            row["x"] += 20.0
            break
    else:
        raise AssertionError("d1-play-pause missing")
    cand_path.write_text(json.dumps(cand, indent=1) + "\n", encoding="utf-8")
    rc = control_position_error.main([str(cand_path), str(REFERENCE)])
    assert rc == 1
    out_txt = capsys.readouterr().out
    assert "[FAIL]" in out_txt
    assert "d1-play-pause" in out_txt
    report = control_position_error.measure(cand, _reference())
    assert report.worst[0][0] == "d1-play-pause"


def test_relative_order_matches_reference() -> None:
    ref_doc = _reference()
    lr, ab = _neighbour_pairs(ref_doc)
    pairs = lr + ab
    assert len(pairs) >= 100
    assert ("d1-in", "d1-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    shipped = _panel()
    viol = _order_violations(shipped, (lr, ab))
    assert not viol, viol
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-out")
    a["x"], b["x"] = b["x"], a["x"]
    viol_sw = _order_violations(swapped, (lr, ab))
    assert any("d1-in" in v and "d1-out" in v for v in viol_sw)


# ----------------------------------------------------------------- contrast


def test_positive_control_low_contrast_fails() -> None:
    assert contrast_check.main([str(LOW)]) == 1


def test_shipped_flx4_skin_meets_aa() -> None:
    rows = contrast_check.check(json.loads(SKIN.read_text()))
    assert rows and all(ok for *_, ok in rows), rows


def test_zero_pairs_is_an_error() -> None:
    manifest = json.loads(SKIN.read_text()) | {"contrast_pairs": []}
    try:
        contrast_check.check(manifest)
    except contrast_check.ManifestError:
        return
    raise AssertionError("zero pairs must not pass")


def test_known_ratio_black_on_white() -> None:
    assert round(contrast_check.contrast_ratio("#000000", "#ffffff"), 1) == 21.0


# ----------------------------------------------------------------- layout file


def test_panel_json_matches_builder() -> None:
    assert json.loads(json.dumps(load_builder().build())) == _panel()
