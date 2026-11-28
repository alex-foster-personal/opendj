"""Strict schema check for every shipped skin manifest (issue #13866)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.skins.manifest_schema import SkinManifestError, load_skin_manifest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
SHIPPED = sorted((ROOT / "data" / "skins").glob("*/skin.json"))


def _write(tmp_path: Path, folder: str, data: dict) -> Path:
    d = tmp_path / folder
    d.mkdir()
    p = d / "skin.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def _good(skin_id: str = "booth-blue") -> dict:
    return {"id": skin_id, "family": "software", "display_name": "Booth", "tokens": {"color": {}}}


def test_unknown_top_level_key_names_key_and_allowed(tmp_path: Path) -> None:
    data = _good() | {"vendor_logo": "x.png"}
    with pytest.raises(SkinManifestError, match=r"vendor_logo.*allowed keys:.*display_name"):
        load_skin_manifest(_write(tmp_path, "booth-blue", data))


def test_bad_family_names_allowed_values() -> None:
    with pytest.raises(SkinManifestError, match=r"\$\.family.*software, hardware, house"):
        load_skin_manifest(FIXTURES / "bad-family-skin.json", folder="bad-family-skin")


def test_id_differs_from_folder_names_both(tmp_path: Path) -> None:
    with pytest.raises(SkinManifestError, match=r"'booth-blue'.*'other-folder'"):
        load_skin_manifest(_write(tmp_path, "other-folder", _good()))


def test_good_manifest_passes(tmp_path: Path) -> None:
    assert load_skin_manifest(_write(tmp_path, "booth-blue", _good()))["id"] == "booth-blue"


def test_shipped_skins_exist() -> None:
    assert SHIPPED


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.parent.name)
def test_every_shipped_skin_passes(path: Path) -> None:
    try:
        load_skin_manifest(path)
    except SkinManifestError as exc:
        pytest.fail(f"{path.relative_to(ROOT)}: {exc}")
