"""apps/stems/bundle_publish.py stays a faithful mirror of the Modal farm.

[if] the mirror drifts from the farm's bundle writer [then] fail, [else stop].

The relay worker writes bundles through ``apps.stems.bundle_publish`` so the
installed app never imports modal (issue #3421). The farm keeps its own
copies because Modal imports that file in a container with no ``apps``. A
mirror rots silently, so this reads the farm's SOURCE (no import, no modal,
same approach and reasoning as ``tests/test_stem_tiers.py``) and fails on
drift:

  - [if] a preset differs in tag, model, overlap, shifts or rung [then] fail
  - [if] a schema constant differs [then] fail
  - [if] the two manifest builders or bundle writers produce different bytes
    for the same input [then] fail

-Claude
"""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path
from typing import Any

import pytest

from apps.stems import bundle_publish

FARM = Path(__file__).resolve().parents[2] / "scripts" / "modal_vocal_farm.py"
MIRRORED_LITERALS = (
    "BAKED_MODELS",
    "DEMUCS_VERSION",
    "STEM_PARTS",
    "STEM_BUNDLE_SCHEMA",
    "STEM_LAYOUT",
)
ENCODER = FARM.with_name("farm_stem_encode.py")

pytestmark = pytest.mark.requirement("STEM-52")


def _farm_tree() -> ast.Module:
    return ast.parse(FARM.read_text(encoding="utf-8"))


def _assigned(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return node.value
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == name:
                return node.value
    raise AssertionError(f"{name} not found in {FARM}")


def _farm_function(tree: ast.Module, name: str, namespace: dict[str, Any]) -> Any:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            module = ast.Module(body=[node], type_ignores=[])
            exec(compile(module, str(FARM), "exec"), namespace)
            return namespace[name]
    raise AssertionError(f"def {name} not found in {FARM}")


def _farm_namespace(tree: ast.Module) -> dict[str, Any]:
    namespace: dict[str, Any] = {"json": json, "time": time, "Path": Path, "Any": Any}
    for name in MIRRORED_LITERALS:
        namespace[name] = ast.literal_eval(_assigned(tree, name))
    return namespace


def test_presets_match_the_farm() -> None:
    value = _assigned(_farm_tree(), "PRESETS")
    assert isinstance(value, ast.Dict)
    farm = {
        ast.literal_eval(key): tuple(ast.literal_eval(arg) for arg in call.args)
        for key, call in zip(value.keys, value.values, strict=True)
        if key is not None and isinstance(call, ast.Call)
    }
    mirror = {
        tag: (p.tag, p.model, p.overlap, p.shifts, p.rung)
        for tag, p in bundle_publish.PRESETS.items()
    }
    assert farm, "parsed no presets from the farm; the probe is blind"
    assert mirror == farm


@pytest.mark.parametrize("name", MIRRORED_LITERALS)
def test_constants_match_the_farm(name: str) -> None:
    assert getattr(bundle_publish, name) == ast.literal_eval(
        _assigned(_farm_tree(), name)
    )


def test_the_by_source_codec_name_matches_the_farm_encoder() -> None:
    """The farm takes STEM_CODEC_BY_SOURCE from scripts/farm_stem_encode.py."""
    tree = ast.parse(ENCODER.read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "STEM_CODEC_BY_SOURCE"
            and node.value is not None
        ):
            assert ast.literal_eval(node.value) == bundle_publish.STEM_CODEC_BY_SOURCE
            return
    raise AssertionError(f"STEM_CODEC_BY_SOURCE not found in {ENCODER}")


def _result(codec: str = "flac") -> dict[str, Any]:
    """One farm result per codec, in the shape ``_analyse`` returns (STEM-75):
    MP3 carries a size policy and no bit depth, FLAC carries PCM_16."""
    audio: dict[str, Any] = {"sample_rate": 44100, "frame_count": 88200, "channels": 2}
    if codec == "flac":
        audio["bit_depth"] = 16
    audio["codec"] = codec
    return {
        "source_sha256": "0" * 64,
        "stem_ext": codec,
        "stem_codec": codec,
        "audio": audio,
        "size_policy": {
            "source_bytes": 1000,
            "source_kbps": 245.0,
            "mp3_settings": (
                {p: "lame_v0_vbr" for p in bundle_publish.STEM_PARTS}
                if codec == "mp3"
                else None
            ),
            "part_bytes": {p: 900 for p in bundle_publish.STEM_PARTS},
            "violations": [],
        },
        "stems": {part: f"{part}-bytes".encode() for part in bundle_publish.STEM_PARTS},
    }


@pytest.mark.parametrize("codec", ["flac", "mp3"])
def test_manifest_matches_the_farm(codec: str) -> None:
    _assert_manifest_matches_the_farm(codec)


def _assert_manifest_matches_the_farm(codec: str) -> None:
    tree = _farm_tree()
    farm_manifest = _farm_function(tree, "_stem_manifest", _farm_namespace(tree))
    stamp = bundle_publish.PRESETS["hdemucs_mmi-ov0.25"].stamp()
    args = ("sid-1", "/music/a.mp3", _result(codec), stamp)
    assert bundle_publish.stem_manifest(*args) == farm_manifest(*args)


@pytest.mark.requirement("STEM-75")
def test_the_farm_manifest_is_v3_and_names_its_codec() -> None:
    manifest = bundle_publish.stem_manifest(
        "sid-1", "/music/a.mp3", _result("mp3"), bundle_publish.PRESETS["htdemucs-ov0.25"].stamp()
    )
    assert manifest["schema_version"] == 3
    assert manifest["layout"] == "demucs4"
    assert manifest["codec"] == "mp3"
    assert set(manifest["files"].values()) == {
        f"{p}.mp3" for p in bundle_publish.STEM_PARTS
    }
    assert manifest["size_policy"]["mp3_settings"]["vocals"] == "lame_v0_vbr"


@pytest.mark.requirement("STEM-75")
def test_a_result_that_does_not_name_its_codec_is_refused() -> None:
    """No guessed extension: before STEM-75 a missing ``stem_ext`` silently
    meant FLAC, which would name MP3 bytes ``.flac``."""
    stamp = bundle_publish.PRESETS["htdemucs-ov0.25"].stamp()
    for key in ("stem_ext", "stem_codec"):
        result = _result("mp3")
        del result[key]
        with pytest.raises(KeyError):
            bundle_publish.stem_manifest("sid-1", "/music/a.mp3", result, stamp)


@pytest.mark.requirement("STEM-75")
@pytest.mark.parametrize(
    ("tier", "codec"), [("L", "flac"), ("M", "by-source"), ("S", "by-source")]
)
def test_routes_ask_for_flac_only_where_the_tier_is_flac(tier: str, codec: str) -> None:
    """Tier L, the scored control arm, asks for FLAC explicitly; every other
    Modal tier asks for the source-format policy (MP3 for an MP3 source)."""
    from apps.stems.tiers import get_tier

    assert bundle_publish.route_stem_codec(tier) == codec
    assert (get_tier(tier).codec == "flac") == (codec == "flac")


@pytest.mark.requires_audio_stack
@pytest.mark.parametrize("codec", ["flac", "mp3"])
def test_bundle_bytes_match_the_farm(tmp_path: Path, codec: str) -> None:
    from apps.stems.stem_size_policy import StemQualityError
    from tests.stems.stem_set_support import compliant_mp3_parts, lossless_parts, mp3_source, publish_result

    tree = _farm_tree()
    namespace = _farm_namespace(tree)
    _farm_function(tree, "_stem_manifest", namespace)
    farm_publish = _farm_function(tree, "_publish_stems_local", namespace)
    preset = bundle_publish.PRESETS["htdemucs-ov0.25"]
    audio = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    if codec == "flac":
        parts, requested = lossless_parts("flac", seed=1), "flac"
    elif codec == "mp3":
        parts, requested = compliant_mp3_parts(audio, seed=1, tmp=tmp_path / "parts"), "by-source"
    result = publish_result(parts, codec)

    if codec == "flac":
        for publisher, data_dir in (
            (farm_publish, tmp_path / "farm"),
            (bundle_publish.publish_stems_local, tmp_path / "ours"),
        ):
            with pytest.raises(StemQualityError):
                publisher("sid-1", audio, result, preset, data_dir, requested_codec=requested)
            assert not (data_dir / "state" / "stems" / "sid-1").exists()
        return

    farm_written, _ = farm_publish("sid-1", audio, result, preset, tmp_path / "farm", requested_codec=requested)
    ours_written, _ = bundle_publish.publish_stems_local(
        "sid-1", audio, result, preset, tmp_path / "ours", requested_codec=requested
    )
    assert ours_written == farm_written > 0
    farm_bundle = tmp_path / "farm" / "state" / "stems" / "sid-1"
    ours_bundle = tmp_path / "ours" / "state" / "stems" / "sid-1"
    names = sorted(p.name for p in farm_bundle.iterdir())
    assert names == sorted(p.name for p in ours_bundle.iterdir())
    for name in names:
        assert (ours_bundle / name).read_bytes() == (farm_bundle / name).read_bytes()
    manifest = json.loads((ours_bundle / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["quality_policy"]["verdict"] == "compliant"
    from apps.stems.artifact_quality import read_audio_quality

    source_quality = manifest["source"]["quality"]
    measured_source = read_audio_quality(audio)
    assert source_quality["container"] == "mp3"
    assert source_quality["codec"] == "mp3"
    assert source_quality["bitrate_kbps"] == 320
    assert source_quality["sample_rate_hz"] == 44100
    assert source_quality["channels"] == 2
    assert source_quality["duration_s"] == measured_source.duration_seconds
    assert source_quality["bytes"] == audio.stat().st_size
    assert set(manifest["stem_quality"]) == set(bundle_publish.STEM_PARTS)
    for part in bundle_publish.STEM_PARTS:
        part_path = ours_bundle / f"{part}.mp3"
        part_quality = manifest["stem_quality"][part]
        measured_part = read_audio_quality(part_path)
        assert part_quality["codec"] == "mp3"
        assert part_quality["bitrate_kbps"] == 256
        assert part_quality["bitrate_mode"] == "cbr"
        assert part_quality["part_bytes"] == part_path.stat().st_size
        assert part_quality["part_bytes"] == measured_part.size_bytes


def test_negative_control_a_drifted_mirror_is_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The checks can say no: one changed rung, or one changed schema, fails."""
    tag = "htdemucs-ov0.25"
    original = bundle_publish.PRESETS[tag]
    drifted = dict(bundle_publish.PRESETS)
    drifted[tag] = bundle_publish.Preset(
        original.tag, original.model, original.overlap, original.shifts, original.rung + 1
    )
    monkeypatch.setattr(bundle_publish, "PRESETS", drifted)
    with pytest.raises(AssertionError):
        test_presets_match_the_farm()
    monkeypatch.setattr(bundle_publish, "STEM_BUNDLE_SCHEMA", 99)
    with pytest.raises(AssertionError):
        _assert_manifest_matches_the_farm("mp3")
