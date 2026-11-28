"""[if] P32 practice checks fail [then] the replica is broken, [else stop]."""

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
DEVICE_DIR = ROOT / "tools" / "deck-diagrams" / "devices" / "hercules-p32-dj"
PANEL = DEVICE_DIR / "panel.json"
REFERENCE = DEVICE_DIR / "panel.reference.json"
BUILDER = ROOT / "tools" / "deck-diagrams" / "scripts" / "build_hercules_p32_dj_panel.py"
SKIN = ROOT / "data" / "skins" / "practice-hercules-p32-dj" / "skin.json"
MAP_JSON = ROOT / "apps" / "audio-engine" / "maps" / "device-maps.json"
SCHEMA_DIR = ROOT / "tools" / "deck-diagrams" / "schema"
CONTROL_COUNT = 86
REQUIREMENT = "SKIN-16775"

pytestmark = pytest.mark.requirement(REQUIREMENT)


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_p32_dj_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def wire_key(wire: dict) -> tuple[int, str, int]:
    return (wire["ch"], wire["kind"], wire["id"])


def panel_wires(panel: dict) -> set[tuple[int, str, int]]:
    out: set[tuple[int, str, int]] = set()
    for control in panel["controls"]:
        for key in ("midi", "shift_midi"):
            if control[key] is not None:
                out.add(wire_key(control[key]))
        for layer in (control.get("pad_layers") or {}).values():
            if layer["midi"] is not None:
                out.add(wire_key(layer["midi"]))
            if layer["shift_midi"] is not None:
                out.add(wire_key(layer["shift_midi"]))
    return out


def expected_chart_wires() -> set[tuple[int, str, int]]:
    expected: set[tuple[int, str, int]] = {(1, "cc", 1), (1, "cc", 2), (4, "cc", 2), (4, "note", 1)}
    expected.update((1, "note", ident) for ident in range(1, 6))
    for channel in (2, 3):
        expected.update((channel, "cc", ident) for ident in range(1, 11))
        expected.update((channel + 3, "cc", ident) for ident in range(1, 5))
        expected.update((channel, "note", ident) for ident in range(1, 17))
        expected.update((channel, "note", ident) for ident in range(0x24, 0x64))
    return expected


def test_panel_pair_matches_builder() -> None:
    """[if] panel files drift from their builder [then] broken, [else stop]."""
    builder = load_builder()
    assert builder.build() == read_json(PANEL)
    assert builder.build_reference() == read_json(REFERENCE)


def test_position_score_passes_and_negative_control_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a moved control still passes position scoring [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    report = control_position_error.measure(read_json(PANEL), read_json(REFERENCE))
    assert report.matched == CONTROL_COUNT
    assert report.p50_px is not None and report.p95_px is not None and report.max_px is not None
    assert report.p95_px <= 8 and report.max_px <= 15
    candidate = read_json(PANEL)
    next(row for row in candidate["controls"] if row["id"] == "d1-play")["x"] += 20
    candidate_path = tmp_path / "panel.json"
    candidate_path.write_text(json.dumps(candidate) + "\n", encoding="utf-8")
    assert control_position_error.main([str(candidate_path), str(REFERENCE)]) == 1
    assert "d1-play" in capsys.readouterr().out


def test_reference_records_measurement_and_inventory() -> None:
    """[if] the reference lacks a genuine trace [then] broken, [else stop]."""
    panel = read_json(PANEL)
    reference = read_json(REFERENCE)
    assert reference["measured"] is True
    assert reference["panel"] == {"w": 355.0, "d": 238.0}
    trace = reference["trace"]
    assert trace["source_pdf_sha256"] == "fe1e525aa5d8583a34d542bfe8af99fd6cd349ce690c69dab922296379f339ff"
    assert trace["source_image_sha256"] == "20deaf6a870585d5fa6b27d2aa92c0332c9ed96ff5193cae3ccc8380f21310b5"
    assert trace["deck_trace"] == {"deck_1": "left-to-right pass", "deck_2": "right-to-left pass"}
    assert trace["measurement_passes"] == ["primary trace", "independent repeat trace"]
    assert len(trace["repeat_controls"]) == 6 and 0 < trace["repeat_spread_mm"] <= 1.0
    assert len(panel["controls"]) == len(reference["controls"]) == CONTROL_COUNT
    assert {row["id"] for row in panel["controls"]} == {row["id"] for row in reference["controls"]}
    panel_by_id = {row["id"]: row for row in panel["controls"]}
    assert any(
        tuple(panel_by_id[f"d1-{name}"][field] for field in ("x", "y", "w", "h"))
        != tuple(panel_by_id[f"d2-{name}"][field] for field in ("x", "y", "w", "h"))
        for name in ("loop-encoder", "filter-encoder", "play", "pad-6")
    )
    assert all(len(row["px"]) == 4 for row in reference["controls"])
    assert all(row["fig"] in {"1", "2", "3", "4", "5", "6", "7"} for row in panel["controls"])
    for row in reference["controls"]:
        x, y, w, h = _mm_from_px_row(row["px"], trace)
        assert all(
            abs(got - want) <= 0.06
            for got, want in zip((row["x"], row["y"], row["w"], row["h"]), (x, y, w, h), strict=True)
        )
    primary = {row["id"]: tuple(row["px"]) for row in reference["controls"]}
    repeat = trace["repeat_pass"]
    assert any(tuple(repeat[cid]) != tuple(primary[cid]) for cid in trace["repeat_controls"])
    assert len({tuple(repeat[cid][i] - primary[cid][i] for i in range(4)) for cid in trace["repeat_controls"]}) > 1


def test_expected_physical_inventory_and_neighbour_order() -> None:
    """[if] traced controls lose physical inventory or order [then] broken, [else stop]."""
    panel = read_json(PANEL)
    expected: set[str] = {"browse-encoder", "rec", "slip", "headphone-minus", "headphone-plus", "crossfader"}
    for deck in (1, 2):
        prefix = f"d{deck}-"
        expected.update(
            f"{prefix}{name}"
            for name in ("shift", "sync", "cue", "play", "loop-encoder", "filter-encoder", "load", "pfl")
        )
        expected.update(f"{prefix}{name}" for name in ("channel-fader", "low", "mid", "high"))
        expected.update(f"{prefix}fx-{index}" for index in range(1, 5))
        expected.update(f"{prefix}fx-{index}-button" for index in range(1, 5))
        expected.update(f"{prefix}mode-{mode}" for mode in ("hot-cue", "beat-loop", "slicer", "sampler"))
        expected.update(f"{prefix}pad-{pad}" for pad in range(1, 17))
    assert {row["id"] for row in panel["controls"]} == expected
    assert len(expected) == CONTROL_COUNT
    assert all(row["x"] >= 0 and row["y"] >= 0 for row in panel["controls"])
    assert all(row["x"] + row["w"] <= 355 and row["y"] + row["h"] <= 238 for row in panel["controls"])
    lr, ab = _neighbour_pairs(read_json(REFERENCE))
    assert len(lr) + len(ab) >= 100
    assert not _order_violations(panel, (lr, ab))
    by_id = {row["id"]: row for row in panel["controls"]}
    assert by_id["d1-shift"]["x"] < by_id["d1-sync"]["x"] < by_id["d1-cue"]["x"] < by_id["d1-play"]["x"]
    assert by_id["d1-pad-1"]["y"] < by_id["d1-pad-5"]["y"]


def test_panel_validates_against_both_schemas() -> None:
    """[if] either committed panel document violates its schema [then] broken, [else stop]."""
    jsonschema.Draft202012Validator(read_json(SCHEMA_DIR / "panel-layout.schema.json")).validate(read_json(PANEL))
    jsonschema.Draft202012Validator(read_json(SCHEMA_DIR / "panel-reference.schema.json")).validate(
        read_json(REFERENCE)
    )
    controls = read_json(PANEL)["controls"]
    assert len({control["id"] for control in controls}) == CONTROL_COUNT
    assert all(0 <= control["x"] <= 355 and 0 <= control["y"] <= 238 for control in controls)


def test_every_wire_is_a_map_binding_or_hint_and_undrawn_is_accounted() -> None:
    """[if] a panel wire is absent from the real map [then] broken, [else stop]."""
    exported = next(row for row in read_json(MAP_JSON)["maps"] if row["nameMatch"] == r"\bP32\s*DJ\b")
    available = {wire_key(row["source"]) for row in exported["bindings"] + exported["hints"]}
    panel = read_json(PANEL)
    assert panel_wires(panel) <= available
    builder = load_builder()
    assert available == panel_wires(panel) | set(builder.UNDRAWN_WIRES)
    assert not panel_wires(panel) & set(builder.UNDRAWN_WIRES)
    assert all(builder.UNDRAWN_WIRES.values())
    assert available == expected_chart_wires()


def test_distinct_physical_controls_do_not_share_wires() -> None:
    """[if] distinct physical controls claim one wire [then] broken, [else stop]."""
    panel = read_json(PANEL)
    owners: dict[tuple[int, str, int], set[str]] = {}
    for control in panel["controls"]:
        for wire in (control["midi"], control["shift_midi"]):
            if wire is not None:
                owners.setdefault(wire_key(wire), set()).add(control["id"])
        for layer in (control.get("pad_layers") or {}).values():
            if layer["midi"] is not None:
                owners.setdefault(wire_key(layer["midi"]), set()).add(control["id"])
    assert all(len(control_ids) == 1 for control_ids in owners.values())


def test_manual_control_labels_and_global_button_polarity() -> None:
    """[if] physical labels or volume polarity drift [then] broken, [else stop]."""
    controls = {row["id"]: row for row in read_json(PANEL)["controls"]}
    assert controls["d1-fx-1"]["label"] == "FX 1 AMOUNT"
    assert controls["d1-fx-4"]["label"] == "DRY/WET"
    assert controls["d1-fx-4-button"]["label"] == "MACRO FX ON"
    assert controls["headphone-minus"]["midi"] == {"ch": 1, "kind": "note", "id": 0x05}
    assert controls["headphone-plus"]["midi"] == {"ch": 1, "kind": "note", "id": 0x04}


def test_pad_layers_are_independent_and_exact() -> None:
    """[if] pad layers reuse the wrong deck or shifted wire [then] broken, [else stop]."""
    panel = read_json(PANEL)
    assert set(panel["pad_layer_groups"]) == {"d1", "d2"}
    expected_modes = ["hot_cue", "beat_loop", "slicer", "sampler"]
    offsets = {"hot_cue": 0x54, "beat_loop": 0x44, "slicer": 0x34, "sampler": 0x24}
    for deck in (1, 2):
        group = panel["pad_layer_groups"][f"d{deck}"]
        assert [mode["id"] for mode in group["modes"]] == expected_modes
        for pad in range(1, 17):
            control = next(row for row in panel["controls"] if row["id"] == f"d{deck}-pad-{pad}")
            assert set(control["pad_layers"]) == set(expected_modes)
            assert control["midi"] == control["pad_layers"]["hot_cue"]["midi"]
            for mode, base in offsets.items():
                layer = control["pad_layers"][mode]
                assert layer["midi"] == {"ch": deck + 1, "kind": "note", "id": base + pad - 1}
                assert layer["shift_midi"] is None
        for _index, mode in enumerate(expected_modes, start=1):
            selector = next(row for row in panel["controls"] if row["id"] == f"d{deck}-mode-{mode.replace('_', '-')}")
            assert selector["pad_layer_select"] == {"base": mode, "shift": mode}


def test_manifest_contrast_and_real_practice_route() -> None:
    """[if] the manifest contrast or route check fails [then] broken, [else stop]."""
    manifest = read_json(SKIN)
    assert manifest["id"] == "practice-hercules-p32-dj"
    assert manifest["family"] == "hardware"
    assert manifest["display_name"] == "Practice: 2-deck 32-pad DJ controller"
    assert manifest["controls"] == {
        "device_layout": "tools/deck-diagrams/devices/hercules-p32-dj/panel.json",
        "device_map": "HERCULES_P32_DJ_MAP",
    }
    assert manifest["practice"] == {
        "route": "/practice/hercules-p32-dj",
        "cli": "opendj practice hercules-p32-dj",
    }
    contrast = contrast_check.check(manifest)
    assert contrast and all(ok for *_, ok in contrast), contrast
    assert manifest["inspired_by_note"] == "works with Hercules P32 DJ MIDI; schematic replica, no vendor marks"
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    assert "hercules-p32-dj" in client.get("/api/v1/practice/devices").json()["devices"]
    response = client.get("/api/v1/practice/devices/hercules-p32-dj")
    assert response.status_code == 200
    assert len(response.json()["controls"]) == CONTROL_COUNT


def test_no_vendor_graphics_or_marked_assets_were_added() -> None:
    """[if] the replica tree contains vendor graphics [then] broken, [else stop]."""
    assert not list(DEVICE_DIR.glob("*.png"))
    assert not list(DEVICE_DIR.glob("*.jpg"))
    assert not list(DEVICE_DIR.glob("*.jpeg"))
    added_text = "\n".join(
        path.read_text(encoding="utf-8") for path in (DEVICE_DIR / "device.json", PANEL, REFERENCE, BUILDER, SKIN)
    ).lower()
    assert "logo" not in added_text and "wordmark" not in added_text
    assert not any(
        path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".woff", ".woff2"}
        for path in DEVICE_DIR.rglob("*")
    )
