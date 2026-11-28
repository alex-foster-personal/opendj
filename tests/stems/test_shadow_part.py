"""Shadow stem part resolution (issue #15198)."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.stems.artifacts import StemArtifactError, load_stem_bundle
from apps.stems.shadow_part import resolve_shadow_part_path
from tests.health_lights.fixtures import write_stem_bundle


@pytest.mark.requirement("STEMS-16181")
def test_resolve_shadow_part_returns_validated_bundle_path(tmp_path: Path) -> None:
    """[if] the bundle has vocals [then] the path equals bundle.files.vocals, [else stop]."""
    stable_id = "shadow-track"
    write_stem_bundle(tmp_path, stable_id)
    resolved = resolve_shadow_part_path(stable_id, "vocals", roots=[tmp_path])
    expected = load_stem_bundle(stable_id, roots=[tmp_path]).files["vocals"]
    assert resolved == expected
    assert resolved.is_file()


@pytest.mark.requirement("STEMS-16181")
def test_resolve_shadow_part_refuses_missing_part(tmp_path: Path) -> None:
    """[if] drums is absent from a roformer bundle [then] StemArtifactError, [else stop]."""
    stable_id = "no-drums"
    write_stem_bundle(tmp_path, stable_id)
    with pytest.raises(StemArtifactError, match="has no part 'drums'"):
        resolve_shadow_part_path(stable_id, "drums", roots=[tmp_path])
