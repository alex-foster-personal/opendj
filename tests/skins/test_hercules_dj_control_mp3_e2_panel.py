"""requirement: SKIN-16774

[if] the MP3 e2 replica regresses [then] broken, [else stop].
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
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
from tests.skins.test_skin_checks import _mm_from_px_row, _neighbour_pairs, _order_violations

ROOT = Path(__file__).resolve().parents[2]
DEVICE = ROOT / "tools/deck-diagrams/devices/hercules-dj-control-mp3-e2"
BUILDER = ROOT / "tools/deck-diagrams/scripts/build_hercules_dj_control_mp3_e2_panel.py"
SCAFFOLDER = ROOT / "tools/deck-diagrams/scripts/new_panel.py"
PANEL = DEVICE / "panel.json"
REFERENCE = DEVICE / "panel.reference.json"
SKIN = ROOT / "data/skins/practice-hercules-dj-control-mp3-e2/skin.json"
SCHEMA_DIR = ROOT / "tools/deck-diagrams/schema"
DEVICE_MAPS = ROOT / "apps/audio-engine/maps/device-maps.json"
CONTROL_COUNT = 49
NAME_MATCH = r"DJ\s*Control\s*MP3\s*e2"

pytestmark = pytest.mark.requirement("SKIN-16774")


def load_builder() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_hercules_dj_control_mp3_e2_panel", BUILDER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _panel() -> dict:
    return json.loads(PANEL.read_text(encoding="utf-8"))


def _reference() -> dict:
    return json.loads(REFERENCE.read_text(encoding="utf-8"))


def _export() -> dict:
    maps = [m for m in json.loads(DEVICE_MAPS.read_text(encoding="utf-8"))["maps"] if m["nameMatch"] == NAME_MATCH]
    assert len(maps) == 1
    return maps[0]


def _wire_key(wire: dict) -> tuple[int, str, int]:
    return (wire["ch"], wire["kind"], wire["id"])


def _iter_wires(panel: dict) -> list[tuple[str, dict]]:
    rows: list[tuple[str, dict]] = []
    for control in panel["controls"]:
        for field in ("midi", "shift_midi"):
            wire = control.get(field)
            if wire is not None:
                rows.append((control["id"], wire))
        for layer in (control.get("pad_layers") or {}).values():
            for field in ("midi", "shift_midi"):
                wire = layer.get(field)
                if wire is not None:
                    rows.append((control["id"], wire))
    return rows


def _serialized(value: dict) -> bytes:
    return (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


def test_builder_pin() -> None:
    """[if] panel files drift from the committed builder [then] broken, [else stop]."""
    builder = load_builder()
    assert _serialized(builder.build()) == PANEL.read_bytes()
    assert _serialized(builder.build_reference()) == REFERENCE.read_bytes()


def test_scaffold_checkpoint_is_reproducible_without_touching_measured_pair(tmp_path: Path) -> None:
    """[if] the disposable scaffold is not 33 unmeasured rows [then] broken, [else stop]."""
    result = subprocess.run(
        [sys.executable, str(SCAFFOLDER), DEVICE.name, "--out-root", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    scaffold_dir = tmp_path / DEVICE.name
    scaffold = json.loads((scaffold_dir / "panel.json").read_text(encoding="utf-8"))
    reference = json.loads((scaffold_dir / "panel.reference.json").read_text(encoding="utf-8"))
    assert len(scaffold["controls"]) == 33
    assert scaffold["measured"] is False and reference["measured"] is False
    assert scaffold["scaffold"]["bindings"] == 33


def test_executable_builder_writes_byte_identical_pair(tmp_path: Path) -> None:
    """[if] the executable builder output differs from committed bytes [then] broken, [else stop]."""
    result = subprocess.run(
        [sys.executable, str(BUILDER), "--out-dir", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "panel.json").read_bytes() == PANEL.read_bytes()
    assert (tmp_path / "panel.reference.json").read_bytes() == REFERENCE.read_bytes()


def test_shipped_measured_pair_passes(capsys) -> None:
    """[if] control_position_error is not PASS on the shipped pair [then] broken, [else stop]."""
    assert control_position_error.main([str(PANEL), str(REFERENCE)]) == 0
    assert capsys.readouterr().out.startswith("[PASS]")


def test_negative_moved_play_fails(tmp_path: Path, capsys) -> None:
    """[if] a 20 mm play shift still passes position error [then] broken, [else stop]."""
    candidate = copy.deepcopy(_panel())
    next(row for row in candidate["controls"] if row["id"] == "d1-play")["x"] += 20
    path = tmp_path / "panel.json"
    path.write_text(json.dumps(candidate, indent=1) + "\n", encoding="utf-8")
    assert control_position_error.main([str(path), str(REFERENCE)]) == 1
    assert "d1-play" in capsys.readouterr().out


def test_reference_trace_and_relative_order() -> None:
    """[if] trace metadata or neighbour order is absent [then] broken, [else stop]."""
    panel, reference = _panel(), _reference()
    assert reference["measured"] is True
    assert reference["panel"] == panel["panel"] == {"w": 265.0, "d": 187.0}
    trace = reference["trace"]
    builder = load_builder()
    assert trace["source_url"] == builder.SOURCE_URL
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_pdf_sha256"])
    assert re.fullmatch(r"[0-9a-f]{64}", trace["source_image_sha256"])
    assert trace["image_px"] == list(builder.IMAGE_PX)
    assert trace["panel_px"] == builder.PLATE_PX
    assert trace["mm_per_px"] == {"x": builder.MM_PER_PX_X, "y": builder.MM_PER_PX_Y}
    assert trace["panel_px"]["x0"] < trace["panel_px"]["x1"] < trace["image_px"][0]
    assert trace["panel_px"]["y0"] < trace["panel_px"]["y1"] < trace["image_px"][1]
    assert trace["repeat_spread_mm"] == builder.repeat_spread_mm()
    assert trace["repeat_spread_mm"] >= 0
    assert trace["repeat_controls"] == sorted(trace["repeat_pass"])
    assert trace["repeat_pass"] == {key: list(value) for key, value in sorted(builder._PX_REPEAT.items())}
    first_boxes = {row["id"]: row["px"] for row in reference["controls"]}
    spread = 0.0
    for control_id, repeat in trace["repeat_pass"].items():
        original, repeated = first_boxes[control_id], repeat
        assert trace["panel_px"]["x0"] <= repeated[0] < repeated[2] <= trace["panel_px"]["x1"]
        assert trace["panel_px"]["y0"] <= repeated[1] < repeated[3] <= trace["panel_px"]["y1"]
        first_center = builder._centre(tuple(original))
        repeat_center = builder._centre(tuple(repeated))
        spread = max(
            spread, ((first_center[0] - repeat_center[0]) ** 2 + (first_center[1] - repeat_center[1]) ** 2) ** 0.5
        )
    assert round(spread, 1) == trace["repeat_spread_mm"]
    for row in reference["controls"]:
        expected = _mm_from_px_row(row["px"], trace)
        assert all(
            abs(got - want) <= 0.06
            for got, want in zip((row["x"], row["y"], row["w"], row["h"]), expected, strict=True)
        )
    left_right, above_below = _neighbour_pairs(reference)
    assert len(left_right) + len(above_below) >= 20
    assert not _order_violations(panel, (left_right, above_below))


def test_manual_callout_figures_are_preserved() -> None:
    """[if] a traced control has the wrong manual callout [then] broken, [else stop]."""
    by_id = {control["id"]: control["fig"] for control in _panel()["controls"]}
    for deck in (1, 2):
        expected = {
            "master-tempo": "2",
            "pitch": "3",
            "loops-fx": "4",
            "treble": "5",
            "mid": "5",
            "bass": "5",
            "pitch-bend-minus": "1-",
            "pitch-bend-plus": "1+",
            "sync": "13",
            "prev": "21",
            "next": "12",
            "listen": "20",
            "load": "18",
            "volume": "17",
            "jog": "16",
            "cue": "15",
            "play": "14",
        }
        for tail, fig in expected.items():
            assert by_id[f"d{deck}-{tail}"] == fig
        for pad in range(1, 5):
            assert by_id[f"d{deck}-pad-{pad}"] == "11"
    for control_id, fig in {
        "scratch": "7",
        "automix": "9",
        "browse-up": "8",
        "folders": "6",
        "files": "10",
        "browse-down": "8",
        "crossfader": "19",
    }.items():
        assert by_id[control_id] == fig


def test_schemas_geometry_and_controls() -> None:
    """[if] either panel schema fails or a rectangle escapes [then] broken, [else stop]."""
    panel, reference = _panel(), _reference()
    jsonschema.Draft202012Validator(
        json.loads((SCHEMA_DIR / "panel-layout.schema.json").read_text(encoding="utf-8"))
    ).validate(panel)
    jsonschema.Draft202012Validator(
        json.loads((SCHEMA_DIR / "panel-reference.schema.json").read_text(encoding="utf-8"))
    ).validate(reference)
    assert "measured" not in panel and "scaffold" not in panel
    ids = [control["id"] for control in panel["controls"]]
    assert len(ids) == len(set(ids)) == CONTROL_COUNT
    for control in panel["controls"]:
        assert control["fig"] and control["label"] and control["does"]
        assert control["x"] + control["w"] <= panel["panel"]["w"]
        assert control["y"] + control["h"] <= panel["panel"]["d"]


def test_every_wire_is_bound_or_hinted_and_accounted_for() -> None:
    """[if] a panel wire is absent from the map or duplicated [then] broken, [else stop]."""
    builder = load_builder()
    dmap = _export()
    allowed = {_wire_key(row["source"]) for row in dmap["bindings"]} | {
        _wire_key(row["source"]) for row in dmap["hints"]
    }
    panel = _panel()
    physical = [
        _wire_key(wire) for control in panel["controls"] for wire in (control["midi"], control["shift_midi"]) if wire
    ]
    assert len(physical) == len(set(physical))
    assert set(physical) <= allowed
    assert allowed - set(physical) == builder.UNDRAWN_WIRES
    for control in panel["controls"]:
        for layer in (control.get("pad_layers") or {}).values():
            for wire in (layer["midi"], layer["shift_midi"]):
                if wire is not None:
                    assert _wire_key(wire) in allowed


def test_pad_layers_are_independent_and_complete() -> None:
    """[if] either deck lacks loop/effects pad layers [then] broken, [else stop]."""
    panel = _panel()
    for deck in (1, 2):
        group = panel["pad_layer_groups"][f"d{deck}"]
        assert group["default_mode"] == "loops"
        assert {mode["id"] for mode in group["modes"]} == {"loops", "effects"}
        for pad in range(1, 5):
            control = next(row for row in panel["controls"] if row["id"] == f"d{deck}-pad-{pad}")
            assert control["pad_layer_group"] == f"d{deck}"
            assert set(control["pad_layers"]) == {"loops", "effects"}
            assert control["pad_layers"]["loops"]["midi"]["id"] == (pad if deck == 1 else 20 + pad)
            assert control["pad_layers"]["effects"]["midi"]["id"] == (4 + pad if deck == 1 else 24 + pad)
            assert control["pad_layers"]["loops"]["shift_midi"] is None
            assert control["pad_layers"]["effects"]["shift_midi"] is None
            assert control["pad_layers"]["loops"]["midi"] == control["midi"]
            assert control["pad_layers"]["effects"]["midi"] == control["shift_midi"]


def test_practice_skin_contrast_passes() -> None:
    """[if] contrast_check does not exit 0 on the skin manifest [then] broken, [else stop]."""
    rows = contrast_check.check(json.loads(SKIN.read_text(encoding="utf-8")))
    assert rows and all(ok for *_, ok in rows), rows


def test_practice_device_route() -> None:
    """[if] the real practice route does not serve 49 controls [then] broken, [else stop]."""
    app = FastAPI()
    app.include_router(practice.router, prefix="/api/v1")
    client = TestClient(app)
    listing = client.get("/api/v1/practice/devices")
    assert listing.status_code == 200
    assert "hercules-dj-control-mp3-e2" in listing.json()["devices"]
    response = client.get("/api/v1/practice/devices/hercules-dj-control-mp3-e2")
    assert response.status_code == 200
    document = response.json()
    assert document["device"] == "hercules-dj-control-mp3-e2"
    assert document["device_map"] == "HERCULES_MP3_E2_MAP"
    assert [control["id"] for control in document["controls"]] == [control["id"] for control in _panel()["controls"]]
    assert len(document["controls"]) == CONTROL_COUNT


def test_skin_identity_is_neutral_and_mark_free() -> None:
    """[if] the skin adds a vendor mark or non-neutral display name [then] broken, [else stop]."""
    skin = json.loads(SKIN.read_text(encoding="utf-8"))
    assert skin["id"] == "practice-hercules-dj-control-mp3-e2"
    assert skin["family"] == "hardware"
    assert skin["inspired_by_note"] == "works with Hercules DJ Control MP3 e2 MIDI; schematic replica, no vendor marks"
    assert skin["display_name"] == "Practice: 2-deck USB controller"
    assert skin["legal"]["checklist_signed"] is False
    assert skin["controls"] == {
        "device_layout": "tools/deck-diagrams/devices/hercules-dj-control-mp3-e2/panel.json",
        "device_map": "HERCULES_MP3_E2_MAP",
    }
    assert skin["practice"] == {
        "route": "/practice/hercules-dj-control-mp3-e2",
        "cli": "opendj practice hercules-dj-control-mp3-e2",
    }
    assert skin["evidence"]["references"] == []
    assert skin["contrast_pairs"] == [
        ["label", "control", "text"],
        ["label", "panel", "text"],
        ["inert_label", "control", "text"],
        ["control_edge", "panel", "ui"],
        ["accent", "panel", "ui"],
        ["accent", "control", "ui"],
    ]
    for path in (PANEL, REFERENCE, SKIN, DEVICE / "device.json"):
        assert not re.search(r"Hercules.{0,20}(logo|wordmark|photo)", path.read_text(encoding="utf-8"), re.I), path
    assert not [path for path in DEVICE.iterdir() if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}]
