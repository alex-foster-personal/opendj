"""SHA-256 file hashes for manifest-led recording bundles (private-path-redacted section 6).

Only regular files inside the resolved session directory are hashed; each result
keys the digest by its POSIX path relative to the session directory.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

_CHUNK = 1 << 20


class BundleHashError(ValueError):
    """A bundle file cannot be hashed safely."""

    def __init__(self, path: str, reason: str) -> None:
        super().__init__(f"{path}: {reason}")
        self.path = path


def _contained(session_dir: Path, requested: str | Path) -> tuple[Path, str]:
    root = session_dir.resolve(strict=True)
    target = (root / requested).resolve()
    if not target.is_relative_to(root):
        raise BundleHashError(str(requested), "escapes the session directory")
    return target, target.relative_to(root).as_posix()


def hash_bundle_file(session_dir: Path, requested: str | Path) -> tuple[str, str]:
    """Return ``(relative_posix_path, sha256_hex)`` for one file inside ``session_dir``."""
    target, rel = _contained(session_dir, requested)
    if not target.exists():
        raise BundleHashError(rel, "file is missing")
    if not target.is_file():
        raise BundleHashError(rel, "not a regular file")
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return rel, digest.hexdigest()


def hash_bundle_files(session_dir: Path, requested: Iterable[str | Path]) -> dict[str, str]:
    """Hash every requested file; keys are sorted relative POSIX paths."""
    pairs = (hash_bundle_file(session_dir, path) for path in requested)
    return dict(sorted(pairs))
