"""The payload's filelock load-site keys are read against the filelock uv.lock installs.

``scripts/payload_runtime_allowlist.py`` keys filelock's ``CDLL(None)`` sites by
``path:line`` and names the filelock version they were read from. A lock bump
moves those lines, and until now that surfaced only when a release build's
payload scan failed (filelock 4.2.1 to 4.3.3 in #17228 stopped the alpha.3
build). This fast check fails the same bump at PR time instead: the version in
the allowlist's comment must be the one uv.lock pins.

-Claude
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = REPO_ROOT / "scripts/payload_runtime_allowlist.py"
LOCK = REPO_ROOT / "uv.lock"
READ_FROM = re.compile(r"#\s*filelock (?P<version>\d+\.\d+\.\d+) \(uv\.lock\)")


def _locked_filelock_versions() -> set[str]:
    lock = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    return {package["version"] for package in lock["package"] if package["name"] == "filelock"}


@pytest.mark.requirement("INSTALL-17233")
def test_filelock_allowlist_keys_name_the_locked_filelock() -> None:
    """[if] uv.lock pins a filelock the allowlist keys were not read from [then] this fails, [else stop]."""
    read_from = {match.group("version") for match in READ_FROM.finditer(ALLOWLIST.read_text(encoding="utf-8"))}
    assert len(read_from) == 1, f"expected one '# filelock X (uv.lock)' marker in {ALLOWLIST.name}, found {read_from}"
    locked = _locked_filelock_versions()
    assert locked == read_from, (
        f"uv.lock pins filelock {sorted(locked)} but the payload allowlist's filelock keys were read from "
        f"{sorted(read_from)}: re-read each pylib/filelock CDLL site in the new version and re-key it"
    )
