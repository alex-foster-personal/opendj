"""Beatgrid JSON capture fixture integrity (issue #13130).

Regression one-liners:
  - if the beatgrid fallback fixture changes without its manifest then broken
  - if a re-capture writes stale capture_version metadata then broken
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from tests.analysis_beatgrid.fixture_manifest import (
    BEATGRID_FALLBACK_CAPTURE,
    BEATGRID_FALLBACK_CAPTURE_MANIFEST,
    FixtureManifestMismatch,
    build_recapture_manifest,
    verify_json_capture,
)


def test_beatgrid_fallback_fixture_checksum_matches_manifest() -> None:
    """[if] a manifest checksum matches [then] verified load succeeds, [else stop]."""
    payload = verify_json_capture(BEATGRID_FALLBACK_CAPTURE, BEATGRID_FALLBACK_CAPTURE_MANIFEST)
    assert "beatgrid_fallback_ok" in payload


def test_beatgrid_fallback_fixture_byte_drift_fails(tmp_path: Path) -> None:
    """[if] a fixture byte changes [then] verification fails before parse, [else stop]."""
    tampered = tmp_path / BEATGRID_FALLBACK_CAPTURE.name
    tampered.write_bytes(BEATGRID_FALLBACK_CAPTURE.read_bytes() + b" ")
    manifest = tmp_path / BEATGRID_FALLBACK_CAPTURE_MANIFEST.name
    manifest.write_bytes(BEATGRID_FALLBACK_CAPTURE_MANIFEST.read_bytes())
    with pytest.raises(FixtureManifestMismatch, match="byte length drifted"):
        verify_json_capture(tampered, manifest)


def test_recapture_manifest_stamps_the_capture_day() -> None:
    """[if] a recapture is requested [then] capture_version is the capture day, [else stop]."""
    body = b'{"schema": "stub"}\n'
    when = datetime(2026, 11, 13, tzinfo=UTC)
    manifest = build_recapture_manifest(
        fixture_name="beatgrid-fallback-unmapped-captured.json",
        fixture_bytes=body,
        capture_day=date(2026, 11, 13),
    )
    assert manifest["capture_version"] == when.date().isoformat()
    assert manifest["files"]["beatgrid-fallback-unmapped-captured.json"]["bytes"] == len(body)
