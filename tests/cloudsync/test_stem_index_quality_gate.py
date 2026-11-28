"""Rebuild indexes only bundles with an exact compliant quality verdict (STEM-16355).

[if] a bundle lacks a compliant verdict [then] rebuild skips it with a warning, [else stop].
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from apps.cloud.stem_index import (
    MANIFEST_FILENAME,
    StemIndexError,
    build_index_from_local_manifests,
)

pytestmark = pytest.mark.requirement("STEM-16355")


def _write_bundle(
    root: Path,
    stable_id: str,
    *,
    quality_policy: object = None,
    include_quality_policy: bool = True,
    manifest: object | None = None,
    include_part: bool = True,
    part_bytes: bytes = b"synthetic stem bytes\n",
) -> Path:
    bundle = root / stable_id
    bundle.mkdir(parents=True)
    if manifest is None:
        manifest_data: object = {
            "stable_id": stable_id,
            "files": {"vocals": "vocals.mp3"},
        }
        if include_quality_policy:
            assert isinstance(manifest_data, dict)
            manifest_data["quality_policy"] = quality_policy
    else:
        manifest_data = manifest
    (bundle / MANIFEST_FILENAME).write_text(json.dumps(manifest_data) + "\n", encoding="utf-8")
    if include_part:
        (bundle / "vocals.mp3").write_bytes(part_bytes)
    return bundle


def test_missing_quality_policy_is_skipped_with_named_warning(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """[if] quality_policy is absent [then] the bundle is skipped and named, [else stop]."""
    root = tmp_path / "stems"
    bundle = _write_bundle(root, "missing-policy", include_quality_policy=False)

    with caplog.at_level("WARNING"):
        index = build_index_from_local_manifests((root,))

    assert index == {}
    assert bundle.name in caplog.text
    assert "missing quality_policy" in caplog.text


@pytest.mark.parametrize(
    ("quality_policy", "expected"),
    [
        (None, "invalid quality_policy"),
        ([], "invalid quality_policy"),
        ("compliant", "invalid quality_policy"),
        ({}, "missing quality_policy.verdict"),
        ({"verdict": None}, "quality_policy.verdict is None"),
        ({"verdict": "violation"}, "quality_policy.verdict is 'violation'"),
        ({"verdict": "unknown"}, "quality_policy.verdict is 'unknown'"),
        ({"verdict": "Compliant"}, "quality_policy.verdict is 'Compliant'"),
        ({"verdict": " compliant"}, "quality_policy.verdict is ' compliant'"),
    ],
)
def test_non_compliant_verdicts_are_skipped(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    quality_policy: object,
    expected: str,
) -> None:
    """[if] verdict is not exact compliant [then] no entry is built, [else stop]."""
    root = tmp_path / "stems"
    bundle = _write_bundle(root, "rejected-policy", quality_policy=quality_policy)
    _write_bundle(root, "accepted-sibling", quality_policy={"verdict": "compliant"})

    with caplog.at_level("WARNING"):
        index = build_index_from_local_manifests((root,))

    assert set(index) == {"accepted-sibling"}
    assert bundle.name in caplog.text
    assert expected in caplog.text
    assert "accepted-sibling" not in caplog.text


def test_non_object_manifest_is_skipped_without_crashing(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """[if] manifest JSON is not an object [then] it is skipped with a warning, [else stop]."""
    root = tmp_path / "stems"
    bundle = _write_bundle(root, "scalar-manifest", manifest=["not", "an", "object"])

    with caplog.at_level("WARNING"):
        index = build_index_from_local_manifests((root,))

    assert index == {}
    assert bundle.name in caplog.text
    assert "invalid quality_policy" in caplog.text


def test_all_rejected_bundles_are_unchanged_and_each_warning_is_named(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] every candidate is rejected [then] no bytes change and each skip is named, [else stop]."""
    root = tmp_path / "stems"
    missing = _write_bundle(root, "missing-policy", include_quality_policy=False)
    rejected = _write_bundle(root, "rejected-policy", quality_policy={"verdict": "violation"})
    invalid = _write_bundle(root, "invalid-policy", quality_policy=[])
    before = {
        path: path.read_bytes()
        for bundle in (missing, rejected, invalid)
        for path in (bundle / MANIFEST_FILENAME, bundle / "vocals.mp3")
    }

    with caplog.at_level("WARNING"):
        index = build_index_from_local_manifests((root,))

    assert index == {}
    assert "missing-policy: missing quality_policy" in caplog.text
    assert "rejected-policy: quality_policy.verdict is 'violation'" in caplog.text
    assert "invalid-policy: invalid quality_policy" in caplog.text
    assert {path: path.read_bytes() for path in before} == before


def test_compliant_bundle_hashes_manifest_and_declared_part_only(tmp_path: Path) -> None:
    """[if] verdict is compliant [then] index hashes declared disk files, [else stop]."""
    root = tmp_path / "stems"
    bundle = _write_bundle(root, "accepted", quality_policy={"verdict": "compliant"})
    (bundle / "drums.mp3").write_bytes(b"stale unreferenced part")

    index = build_index_from_local_manifests((root,))
    assert index["accepted"] == {
        MANIFEST_FILENAME: hashlib.sha256((bundle / MANIFEST_FILENAME).read_bytes()).hexdigest(),
        "vocals.mp3": hashlib.sha256((bundle / "vocals.mp3").read_bytes()).hexdigest(),
    }


def test_invalid_json_still_raises_instead_of_being_skipped(tmp_path: Path) -> None:
    """[if] manifest JSON is malformed [then] rebuild raises, [else stop]."""
    root = tmp_path / "stems"
    bundle = root / "corrupt"
    bundle.mkdir(parents=True)
    (bundle / MANIFEST_FILENAME).write_text("{", encoding="utf-8")

    with pytest.raises(StemIndexError, match=r"corrupt/manifest\.json is not valid JSON"):
        build_index_from_local_manifests((root,))


def test_compliant_bundle_with_missing_declared_part_still_raises(tmp_path: Path) -> None:
    """[if] compliant manifest names a missing part [then] rebuild raises, [else stop]."""
    root = tmp_path / "stems"
    _write_bundle(
        root,
        "missing-part",
        quality_policy={"verdict": "compliant"},
        include_part=False,
    )

    with pytest.raises(StemIndexError, match=r"missing regular file 'vocals\.mp3'"):
        build_index_from_local_manifests((root,))


def test_later_rejected_root_cannot_shadow_earlier_compliant_bundle(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """[if] later root rejects an id [then] earlier compliant entry remains, [else stop]."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    third = tmp_path / "third"
    stable_id = "same-id"
    first_bundle = _write_bundle(
        first,
        stable_id,
        quality_policy={"verdict": "compliant"},
        part_bytes=b"first eligible bundle\n",
    )
    second_bundle = _write_bundle(
        second,
        stable_id,
        quality_policy={"verdict": "compliant"},
        part_bytes=b"second eligible bundle\n",
    )
    third_bundle = _write_bundle(
        third,
        stable_id,
        quality_policy={"verdict": "violation"},
        part_bytes=b"later rejected bundle\n",
    )
    first_bytes = (first_bundle / "vocals.mp3").read_bytes()
    second_bytes = (second_bundle / "vocals.mp3").read_bytes()

    with caplog.at_level("WARNING"):
        index = build_index_from_local_manifests((first, second, third))

    assert set(index) == {stable_id}
    assert index[stable_id]["vocals.mp3"] == hashlib.sha256(second_bytes).hexdigest()
    assert first_bytes != second_bytes
    assert first_bytes == (first_bundle / "vocals.mp3").read_bytes()
    assert second_bytes == (second_bundle / "vocals.mp3").read_bytes()
    assert (third_bundle / "vocals.mp3").read_bytes() == b"later rejected bundle\n"
    assert third_bundle.name in caplog.text
