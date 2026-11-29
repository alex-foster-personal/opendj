"""Publication enforces byte-derived source ceilings (#11441).

[if] staged parts exceed the source [then] publication refuses them, [else stop].

Both publishers (the app's ``bundle_publish.publish_stems_local`` and the
farm's ``_publish_stems_local``) measure every staged part from its bytes just
before the swap. Real parts from the real encoders; no mocks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.stems import bundle_publish
from apps.stems.stem_size_policy import StemQualityError, stem_set_size_ratio
from tests.stems.stem_set_support import (
    PARTS,
    compliant_mp3_parts,
    lossless_parts,
    mp3_parts_at,
    mp3_source,
    publish_result,
)

pytestmark = [pytest.mark.requirement("STEM-8231"), pytest.mark.requires_audio_stack]

SID = "c" * 40
PRESET = bundle_publish.PRESETS["htdemucs-ov0.25"]


def _farm_publisher() -> Any:
    from tests.stems.test_bundle_publish_mirror import _farm_function, _farm_namespace, _farm_tree

    tree = _farm_tree()
    namespace = _farm_namespace(tree)
    _farm_function(tree, "_stem_manifest", namespace)
    return _farm_function(tree, "_publish_stems_local", namespace)


PUBLISHERS = {"mirror": lambda: bundle_publish.publish_stems_local, "farm": _farm_publisher}


@pytest.fixture(params=sorted(PUBLISHERS))
def publish(request: pytest.FixtureRequest) -> Any:
    return PUBLISHERS[request.param]()


def _bundle(data: Path) -> Path:
    return data / "state" / "stems" / SID


def _staging_entries(data: Path) -> list[Path]:
    from apps.stems.bundle_lock import PUBLISH_DIR_NAME, beside_stem_root

    root = beside_stem_root(data / "state" / "stems") / PUBLISH_DIR_NAME
    return sorted(root.glob(f"{SID}*")) if root.exists() else []


def _snapshot(path: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(path.iterdir()) if p.is_file()}


def test_flac_parts_for_an_mp3_source_are_refused_and_leave_no_bundle(publish: Any, tmp_path: Path) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    data = tmp_path / "data"
    with pytest.raises(StemQualityError, match="flac"):
        publish(
            SID,
            source,
            publish_result(lossless_parts("flac", seed=1), "flac"),
            PRESET,
            data,
            requested_codec="by-source",
        )
    assert not _bundle(data).exists()
    assert _staging_entries(data) == []


@pytest.mark.parametrize("codec", ["flac", "wav"])
def test_explicit_lossless_parts_are_also_refused(publish: Any, tmp_path: Path, codec: str) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    result = publish_result(lossless_parts(codec, seed=1), codec)
    refused = tmp_path / "refused"
    with pytest.raises(StemQualityError):
        publish(SID, source, result, PRESET, refused, requested_codec="by-source")
    assert not _bundle(refused).exists()

    with pytest.raises(StemQualityError):
        publish(SID, source, result, PRESET, tmp_path / "asked", requested_codec=codec)
    assert not _bundle(tmp_path / "asked").exists()


def test_a_compliant_mp3_set_still_publishes(publish: Any, tmp_path: Path) -> None:
    from apps.stems.artifacts import load_stem_bundle

    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    parts = compliant_mp3_parts(source, seed=1, tmp=tmp_path / "parts")
    data = tmp_path / "data"
    publish(SID, source, publish_result(parts, "mp3"), PRESET, data, requested_codec="by-source")
    for part in PARTS:
        assert (_bundle(data) / f"{part}.mp3").read_bytes() == parts[part]
    assert load_stem_bundle(SID, stems_dir=data / "state" / "stems").media_type == "audio/mpeg"


def test_legacy_encoder_floor_cannot_override_source_ceiling(publish: Any, tmp_path: Path) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=128)
    parts = mp3_parts_at(dict.fromkeys(PARTS, 256), seed=1, tmp=tmp_path / "parts")  # the old STEM-8686 floor
    ratio = stem_set_size_ratio(source_bytes=source.stat().st_size, part_sizes={p: len(b) for p, b in parts.items()})
    assert ratio > 1.0, "the set must really be over the source, or this test passes vacuously"
    with pytest.raises(StemQualityError, match=r"bitrate_kbps|size_bytes"):
        publish(SID, source, publish_result(parts, "mp3"), PRESET, tmp_path / "data", requested_codec="by-source")
    assert not _bundle(tmp_path / "data").exists()


@pytest.mark.parametrize(("low_part", "kbps"), [("vocals", 48), ("drums", 64)])
def test_lower_rates_are_allowed(publish: Any, tmp_path: Path, low_part: str, kbps: int) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    rates = {"vocals": 80, "other": 80, "bass": 96, "drums": 96} | {low_part: kbps}
    parts = mp3_parts_at(rates, seed=1, tmp=tmp_path / "parts")
    publish(SID, source, publish_result(parts, "mp3"), PRESET, tmp_path / "data", requested_codec="by-source")
    assert _bundle(tmp_path / "data").exists()


def test_a_set_over_the_source_with_compliant_parts_publishes(publish: Any, tmp_path: Path) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    parts = mp3_parts_at(dict.fromkeys(PARTS, 192), seed=1, tmp=tmp_path / "parts")
    assert sum(map(len, parts.values())) > source.stat().st_size
    publish(SID, source, publish_result(parts, "mp3"), PRESET, tmp_path / "data", requested_codec="by-source")
    assert _bundle(tmp_path / "data").exists()


def test_a_refused_republish_keeps_the_previous_bundle(publish: Any, tmp_path: Path) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    data = tmp_path / "data"
    good = compliant_mp3_parts(source, seed=1, tmp=tmp_path / "parts")
    publish(SID, source, publish_result(good, "mp3"), PRESET, data, requested_codec="by-source")
    before = _snapshot(_bundle(data))
    with pytest.raises(StemQualityError):
        publish(
            SID,
            source,
            publish_result(lossless_parts("flac", seed=2), "flac"),
            PRESET,
            data,
            requested_codec="by-source",
        )
    assert _snapshot(_bundle(data)) == before


def test_parts_whose_bytes_are_not_their_container_are_refused(publish: Any, tmp_path: Path) -> None:
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=320)
    result = publish_result(lossless_parts("flac", seed=1), "mp3")  # .mp3 names, FLAC bytes
    with pytest.raises(StemQualityError):
        publish(SID, source, result, PRESET, tmp_path / "data", requested_codec="by-source")
    assert not _bundle(tmp_path / "data").exists()


@pytest.mark.requirement("STEM-17122")
@pytest.mark.parametrize("kbps", [96, 128])
def test_a_low_bitrate_source_publishes_its_by_source_parts(publish: Any, tmp_path: Path, kbps: int) -> None:
    """[if] the by-source encoder's parts for a 96 or 128 kbps source are refused [then] no stems publish, [else stop]."""
    source = mp3_source(tmp_path / "music" / "a.mp3", kbps=kbps)
    parts = compliant_mp3_parts(source, seed=1, tmp=tmp_path / "parts")
    publish(SID, source, publish_result(parts, "mp3"), PRESET, tmp_path / "data", requested_codec="by-source")
    assert _bundle(tmp_path / "data").exists()
