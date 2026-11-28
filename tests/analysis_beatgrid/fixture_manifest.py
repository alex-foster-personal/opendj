"""Manifest helpers for beatgrid-related JSON capture fixtures.

Mirrors `apps/webui/frontend/tests/unit/fixtures/verified-capture.mjs` so Python
suites reject byte drift before they treat a capture as authoritative input.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA_VERSION = 1

REPO_ROOT = Path(__file__).resolve().parents[2]
BEATGRID_FALLBACK_CAPTURE = (
    REPO_ROOT / "apps/webui/frontend/tests/unit/fixtures/beatgrid-fallback-unmapped-captured.json"
)
BEATGRID_FALLBACK_CAPTURE_MANIFEST = BEATGRID_FALLBACK_CAPTURE.with_suffix(".manifest.json")


class FixtureManifestMismatch(Exception):
    """Committed capture bytes disagree with the locked manifest."""


def build_recapture_manifest(
    *,
    fixture_name: str,
    fixture_bytes: bytes,
    capture_day: date | None = None,
) -> dict[str, Any]:
    """Manifest metadata for a freshly re-captured JSON stub."""
    stamp = (capture_day or datetime.now(UTC).date()).isoformat()
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "capture_version": stamp,
        "files": {
            fixture_name: {
                "bytes": len(fixture_bytes),
                "sha256": hashlib.sha256(fixture_bytes).hexdigest(),
            }
        },
    }


def verify_json_capture(fixture_path: Path, manifest_path: Path) -> Any:
    """Read JSON only after schema, byte count, and sha256 match the manifest."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise FixtureManifestMismatch(
            f"{fixture_path.name}: manifest schema must be {MANIFEST_SCHEMA_VERSION}, "
            f"got {manifest.get('schema_version')!r}"
        )
    try:
        datetime.fromisoformat(str(manifest["capture_version"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise FixtureManifestMismatch(f"{fixture_path.name}: capture_version is not an ISO date") from exc
    capture_name = fixture_path.name
    entry = manifest.get("files", {}).get(capture_name)
    if not isinstance(entry, dict):
        raise FixtureManifestMismatch(f"{fixture_path.name}: manifest has no entry")
    raw_bytes = entry.get("bytes")
    raw_digest = entry.get("sha256")
    if not isinstance(raw_bytes, int) or not isinstance(raw_digest, str):
        raise FixtureManifestMismatch(f"{fixture_path.name}: manifest entry must declare bytes and sha256")
    fixture_bytes = fixture_path.read_bytes()
    if len(fixture_bytes) != raw_bytes:
        raise FixtureManifestMismatch(f"{fixture_path.name}: byte length drifted from manifest")
    actual = hashlib.sha256(fixture_bytes).hexdigest()
    if actual != raw_digest:
        raise FixtureManifestMismatch(
            f"{fixture_path.name}: SHA-256 drifted from manifest; re-capture and regenerate the manifest"
        )
    return json.loads(fixture_bytes.decode("utf-8"))
