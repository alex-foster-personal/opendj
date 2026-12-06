"""SECURITY.md Supported versions must track shipped app release metadata.

[if] SECURITY.md drifts from release metadata [then] a test fails, [else stop].
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from apps.shared import app_version
from scripts import supported_version_statement as svs

pytestmark = pytest.mark.requirement("PLATFORM-14458")

REPO = Path(__file__).resolve().parents[2]
SECURITY_MD = REPO / "SECURITY.md"


def _table(*rows: str) -> str:
    header = (
        f"{svs.SECTION_HEADING}\n\n| Version | Status | Security updates |\n|:--------|:-------|:-----------------|\n"
    )
    return header + "\n".join(rows) + "\n"


def test_live_security_policy_matches_release_metadata() -> None:
    """[if] supported table names different current release [then] test fails, [else stop]."""
    svs.assert_supported_versions_current(SECURITY_MD.read_text(encoding="utf-8"), REPO)


def test_project_version_change_without_security_update_fails(tmp_path: Path) -> None:
    """[if] the project version changes [then] drift fails, [else stop]."""
    pkg = tmp_path / app_version.APP_PACKAGE_REL
    pkg.parent.mkdir(parents=True)
    pkg.write_text(json.dumps({"version": "2.0.0-beta.1"}), encoding="utf-8")
    security = _table("| 1.0 alpha (`app-v1.0.0-alpha.2`) | Current public release | Yes |")
    with pytest.raises(svs.SupportedVersionDrift, match=re.escape("release metadata is 'app-v2.0.0-beta.1'")):
        svs.assert_supported_versions_current(security, tmp_path)


def test_security_policy_without_current_release_row_fails() -> None:
    """[if] security policy has no current supported release row [then] test fails, [else stop]."""
    security = _table("| 1.0 alpha (`app-v1.0.0-alpha.2`) | Previous public release | Yes |")
    with pytest.raises(svs.SupportedVersionDrift, match="no row marked"):
        svs.assert_supported_versions_current(security, REPO)


def _release_root(tmp_path: Path, version: str) -> Path:
    pkg = tmp_path / app_version.APP_PACKAGE_REL
    pkg.parent.mkdir(parents=True)
    pkg.write_text(json.dumps({"version": version}), encoding="utf-8")
    return tmp_path


def test_metadata_ahead_of_the_public_release_passes_as_the_next_release(tmp_path: Path) -> None:
    """[if] metadata is bumped before the release is public and SECURITY.md names it as the next release
    [then] no drift, so main need not claim an unpublished version is out, [else stop]."""
    root = _release_root(tmp_path, "1.0.0-alpha.3")
    security = _table(
        "| 1.0 alpha (`app-v1.0.0-alpha.2`) | Current public release | Yes |",
        "| 1.0 alpha (`app-v1.0.0-alpha.3`) | Next release, in development | Not yet released |",
    )
    svs.assert_supported_versions_current(security, root)


def test_next_release_row_naming_another_version_still_fails(tmp_path: Path) -> None:
    """[if] neither the current nor the next-release row names the metadata version [then] drift fails, [else stop]."""
    root = _release_root(tmp_path, "1.0.0-alpha.4")
    security = _table(
        "| 1.0 alpha (`app-v1.0.0-alpha.2`) | Current public release | Yes |",
        "| 1.0 alpha (`app-v1.0.0-alpha.3`) | Next release, in development | Not yet released |",
    )
    with pytest.raises(svs.SupportedVersionDrift, match=re.escape("release metadata is 'app-v1.0.0-alpha.4'")):
        svs.assert_supported_versions_current(security, root)


def test_next_release_row_alone_is_not_a_current_release(tmp_path: Path) -> None:
    """[if] only a next-release row exists [then] the policy names no supported public release and fails, [else stop]."""
    root = _release_root(tmp_path, "1.0.0-alpha.3")
    security = _table("| 1.0 alpha (`app-v1.0.0-alpha.3`) | Next release, in development | Not yet released |")
    with pytest.raises(svs.SupportedVersionDrift, match="no row marked"):
        svs.assert_supported_versions_current(security, root)


def test_same_version_as_current_and_next_release_fails(tmp_path: Path) -> None:
    """[if] one version is both the current public release and the next release [then] drift fails, [else stop]."""
    root = _release_root(tmp_path, "1.0.0-alpha.3")
    security = _table(
        "| 1.0 alpha (`app-v1.0.0-alpha.3`) | Current public release | Yes |",
        "| 1.0 alpha (`app-v1.0.0-alpha.3`) | Next release, in development | Not yet released |",
    )
    with pytest.raises(svs.SupportedVersionDrift, match="both the current public release and the next release"):
        svs.assert_supported_versions_current(security, root)
