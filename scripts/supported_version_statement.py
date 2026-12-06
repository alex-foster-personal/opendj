"""Parse SECURITY.md supported-version rows against shipped app release metadata.

The metadata version (apps/desktop/electron/package.json) is bumped before that
release is public. SECURITY.md then keeps the published version as the current
public release and names the metadata version in a next-release row, so main
never claims an unpublished version is out. When the release is published, the
next-release row is dropped and the current row moves to it.

- [if] metadata names neither the current public release row nor the next
  release row [then ⛔️] SupportedVersionDrift
- [if] no row is the current public release [then ⛔️] SupportedVersionDrift,
  even when a next-release row exists
- [if] one version is both current and next [then ⛔️] SupportedVersionDrift
"""

from __future__ import annotations

import re
from pathlib import Path

from apps.shared import app_version
from scripts.release_identity import release_tag

SECTION_HEADING = "## Supported versions"
CURRENT_STATUS_PHRASE = "current public release"
NEXT_STATUS_PHRASE = "next release"
APP_V_IN_CELL = re.compile(r"app-v([^`) \]]+)", re.IGNORECASE)


class SupportedVersionDrift(Exception):
    """SECURITY.md Supported versions disagrees with release metadata."""


def supported_versions_section(security_text: str) -> str:
    """Body under ``## Supported versions`` through the next ``##`` heading or EOF."""
    start = security_text.find(SECTION_HEADING)
    if start < 0:
        return ""
    body = security_text[start + len(SECTION_HEADING) :]
    next_heading = body.find("\n## ")
    if next_heading >= 0:
        body = body[:next_heading]
    return body


def release_tag_with_status(security_text: str, status_phrase: str) -> str | None:
    """``app-v<semver>`` from the first row whose status cell contains ``status_phrase``."""
    for line in supported_versions_section(security_text).splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or stripped.startswith("|:"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        if status_phrase not in cells[1].lower():
            continue
        match = APP_V_IN_CELL.search(cells[0])
        if match:
            return release_tag(match.group(1))
    return None


def current_public_release_tag(security_text: str) -> str | None:
    """``app-v<semver>`` from the row whose status is the current public release."""
    return release_tag_with_status(security_text, CURRENT_STATUS_PHRASE)


def next_release_tag(security_text: str) -> str | None:
    """``app-v<semver>`` from the row whose status is the next release (metadata ahead of public)."""
    return release_tag_with_status(security_text, NEXT_STATUS_PHRASE)


def configured_release_tag(repo_root: Path) -> str:
    """Shipping tag ``app-v<semver>`` from ``apps/desktop/electron/package.json``."""
    version = app_version.resolve_app_version({}, repo_root)
    if version == app_version.UNKNOWN_VERSION:
        raise SupportedVersionDrift("release metadata has no readable app version")
    return release_tag(version)


def assert_supported_versions_current(security_text: str, repo_root: Path) -> None:
    """Fail when SECURITY.md lacks a current public release or names the metadata version in neither row."""
    stated = current_public_release_tag(security_text)
    if stated is None:
        raise SupportedVersionDrift(f"{SECTION_HEADING} has no row marked {CURRENT_STATUS_PHRASE!r} with an app-v tag")
    upcoming = next_release_tag(security_text)
    if upcoming == stated:
        raise SupportedVersionDrift(
            f"SECURITY.md names {stated!r} as both the current public release and the next release"
        )
    expected = configured_release_tag(repo_root)
    if expected not in (stated, upcoming):
        raise SupportedVersionDrift(
            f"SECURITY.md names {stated!r} as the current release and {upcoming!r} as the next release; "
            f"release metadata is {expected!r} ({app_version.APP_PACKAGE_REL.as_posix()})"
        )
