"""requirement: SKIN-XDJAZ

if tools/deck-diagrams/devices/xdj-az/panel.json drifts from build_xdj_az_panel.py output then broken
if the XDJ-AZ reference drifts from the builder's trace then broken
if the shipped XDJ-AZ pair fails control_position_error thresholds, or scores exactly zero, then broken
if the XDJ-AZ reference is not a measurement (measured true, px box per control, mm matching px) then broken
if a 20 mm move of d1-play-pause still passes control_position_error then broken
if panel.json breaks a left-right or above-below neighbour order from the reference then broken
if either XDJ-AZ file fails its JSON Schema, has a duplicate id, or a control outside the panel then broken
if the right deck is not a translation of the left deck (same ids, same sizes, one x offset) then broken
if every XDJ-AZ panel wire is not a binding or a hint in the exported XDJ_AZ_MAP then broken
if the practice skin manifest for the XDJ-AZ fails WCAG AA contrast then broken
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import jsonschema

from scripts.skins import contrast_check, control_position_error
from tests.skins.test_skin_checks import (
    _mm_from_px_row,
    _neighbour_pairs,
    _order_violations,
)

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_xdj_az_panel.py"
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "xdj-az"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
DEVICE_MAPS = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SKIN = ROOT / "data" / "skins" / "practice-xdj-az" / "skin.json"


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_xdj_az_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text())


def _reference() -> dict:
    return json.loads(REFERENCE.read_text())


def _roundtrip(doc: object) -> object:
    return json.loads(json.dumps(doc))


# ----------------------------------------------------------------- builder drift


def test_shipped_pair_matches_builder() -> None:
    panel, reference = load_builder().build()
    assert _roundtrip(panel) == _panel()
    assert _roundtrip(reference) == _reference()


# ----------------------------------------------------------------- position check


def test_shipped_pair_passes_position_check(capsys) -> None:
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")
    report = control_position_error.measure(_panel(), _reference())
    assert report.matched == len(_panel()["controls"]) == 172
    assert report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    assert report.max_px > 0


def test_reference_is_a_measurement() -> None:
    panel, ref = _panel(), _reference()
    assert ref["measured"] is True
    assert ref["panel"] == panel["panel"]
    assert [c["id"] for c in ref["controls"]] == [c["id"] for c in panel["controls"]]
    trace = ref["trace"]
    assert trace["source_pdf_sha256"] == "2a56db4cc52c5bbf2371c33cbb0188a15ed28daf841f712cac343f4025f54216"
    assert trace["repeat_spread_mm"] > 0
    for row in ref["controls"]:
        x_mm, y_mm, w_mm, h_mm = _mm_from_px_row(row["px"], trace)
        assert abs(row["x"] - x_mm) <= 0.06, row["id"]
        assert abs(row["y"] - y_mm) <= 0.06, row["id"]
        assert abs(row["w"] - w_mm) <= 0.06, row["id"]
        assert abs(row["h"] - h_mm) <= 0.06, row["id"]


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
    assert len(lr) + len(ab) >= 200
    assert ("d1-loop-in", "d1-loop-out") in lr
    assert ("d1-cue", "d1-play-pause") in ab
    assert ("ch3-trim", "ch1-trim") in lr
    shipped = _panel()
    violations = _order_violations(shipped, (lr, ab))
    assert not violations, violations
    swapped = copy.deepcopy(shipped)
    a = next(r for r in swapped["controls"] if r["id"] == "d1-loop-in")
    b = next(r for r in swapped["controls"] if r["id"] == "d1-loop-out")
    a["x"], b["x"] = b["x"], a["x"]
    assert any("d1-loop-in" in v for v in _order_violations(swapped, (lr, ab)))


# ----------------------------------------------------------------- layout file


def test_files_validate_and_fit_the_panel() -> None:
    panel, ref = _panel(), _reference()
    layout_schema = json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text())
    ref_schema = json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text())
    jsonschema.Draft202012Validator(layout_schema).validate(panel)
    jsonschema.Draft202012Validator(ref_schema).validate(ref)
    ids = [c["id"] for c in panel["controls"]]
    assert len(ids) == len(set(ids))
    w, d = panel["panel"]["w"], panel["panel"]["d"]
    assert (w, d) == (895.0, 504.1)
    for c in panel["controls"]:
        assert c["x"] >= 0 and c["y"] >= 0
        assert c["x"] + c["w"] <= w and c["y"] + c["h"] <= d


def test_right_deck_is_a_translation_of_the_left() -> None:
    by_id = {c["id"]: c for c in _panel()["controls"]}
    left = {k[3:]: v for k, v in by_id.items() if k.startswith("d1-")}
    right = {k[3:]: v for k, v in by_id.items() if k.startswith("d2-")}
    assert left and set(left) == set(right)
    offsets = {round(right[k]["x"] - left[k]["x"], 1) for k in left}
    assert len(offsets) == 1, offsets
    assert offsets.pop() > 500
    for k in left:
        assert (left[k]["y"], left[k]["w"], left[k]["h"]) == (
            right[k]["y"],
            right[k]["w"],
            right[k]["h"],
        ), k


def test_every_wire_is_bound_or_hinted_in_the_map_export() -> None:
    export = json.loads(DEVICE_MAPS.read_text())
    az = next(m for m in export["maps"] if m["nameMatch"] == "XDJ-AZ")
    known = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in az["bindings"]}
    known |= {(h["source"]["ch"], h["source"]["kind"], h["source"]["id"]) for h in az.get("hints", [])}
    bound = {(b["source"]["ch"], b["source"]["kind"], b["source"]["id"]) for b in az["bindings"]}
    n_bound = 0
    for c in _panel()["controls"]:
        for wire in (c["midi"], c["shift_midi"]):
            if wire is None:
                continue
            key = (wire["ch"], wire["kind"], wire["id"])
            assert key in known, f"{c['id']} sends {key}, which XDJ_AZ_MAP neither binds nor hints"
        if (c["midi"]["ch"], c["midi"]["kind"], c["midi"]["id"]) in bound:
            n_bound += 1
    assert n_bound >= 70, n_bound


# ----------------------------------------------------------------- contrast


def test_practice_skin_meets_aa() -> None:
    manifest = json.loads(SKIN.read_text())
    assert manifest["controls"]["device_layout"] == "tools/deck-diagrams/devices/xdj-az/panel.json"
    rows = contrast_check.check(manifest)
    assert rows and all(ok for *_, ok in rows), rows


# Independently transcribed acceptance table, issue #12072: all 19 documented rows.
PAD_OFFSETS = {
    "hot_cue": (0, 1),
    "beat_loop": (2, 3),
    "pad_fx1_page1": (4, None),
    "pad_fx1_page2": (5, None),
    "pad_fx2_page1": (6, None),
    "pad_fx2_page2": (7, None),
    "slip_loop": (None, 8),
    "beat_jump": (9, 10),
    "gate_cue": (11, 12),
    "beat_loop2": (13, 14),
    "key_shift": (15, 16),
    "beat_jump2": (17, 18),
}


def test_all_documented_pad_rows_are_reachable() -> None:
    panel = _panel()
    assert set(panel["pad_layer_groups"]) == {"d1", "d2"}
    assert not any("pad modes other" in item for item in panel["out_of_scope"])
    export = json.loads(DEVICE_MAPS.read_text())
    az = next(m for m in export["maps"] if m["nameMatch"] == "XDJ-AZ")
    known = {
        (r["source"]["ch"], r["source"]["id"]) for r in az["bindings"] + az["hints"] if r["source"]["kind"] == "note"
    }
    for deck in (1, 2):
        group = panel["pad_layer_groups"][f"d{deck}"]
        assert group["default_mode"] == "hot_cue"
        assert {m["id"] for m in group["modes"]} == set(PAD_OFFSETS)
        for pad in range(8):
            control = next(c for c in panel["controls"] if c["id"] == f"d{deck}-pad-{pad + 1}")
            assert control["pad_layer_group"] == f"d{deck}"
            assert set(control["pad_layers"]) == set(PAD_OFFSETS)
            seen = set()
            for mode, offsets in PAD_OFFSETS.items():
                layer = control["pad_layers"][mode]
                for field, offset in zip(("midi", "shift_midi"), offsets, strict=True):
                    wire = layer[field]
                    if offset is None:
                        assert wire is None
                    else:
                        ch, note = (5 if pad < 4 else 9) + deck, 19 * (pad % 4) + offset
                        assert wire == {"ch": ch, "kind": "note", "id": note}
                        assert (ch, note) in known
                        seen.add(note)
            assert len(seen) == 19
        for name, base, shifted in (
            ("hot-cue", "hot_cue", "gate_cue"),
            ("beat-loop", "beat_loop", "beat_loop2"),
            ("slip-loop", "slip_loop", "key_shift"),
            ("beat-jump", "beat_jump", "beat_jump2"),
        ):
            control = next(c for c in panel["controls"] if c["id"] == f"d{deck}-pad-mode-{name}")
            assert control["pad_layer_select"] == {"base": base, "shift": shifted}
            assert control["shift_midi"]["id"] == control["midi"]["id"] + 4
