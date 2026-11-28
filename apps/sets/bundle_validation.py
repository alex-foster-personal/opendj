"""Manifest-led recording bundle integrity validation (private-path-redacted section 6).

Compares a manifest file-hash map to on-disk session files and fails fast on the
first missing path or digest mismatch.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from apps.sets.bundle_hashes import BundleHashError, hash_bundle_file


class BundleValidationError(ValueError):
    """A manifest-listed bundle file is missing or its digest does not match."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path


def validate_bundle_file_hashes(
    session_dir: Path,
    file_hashes: Mapping[str, str],
) -> None:
    """Raise ``BundleValidationError`` on the first missing or tampered relative path."""
    for rel in sorted(file_hashes):
        expected = file_hashes[rel].strip().lower()
        try:
            _rel, actual = hash_bundle_file(session_dir, rel)
        except BundleHashError as exc:
            raise BundleValidationError(exc.path, str(exc).split(": ", 1)[-1]) from exc
        if actual.lower() != expected:
            raise BundleValidationError(rel, "digest mismatch")
