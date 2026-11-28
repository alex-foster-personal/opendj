"""The fixture resolver has one owner: `apps/sync/usb/pioneer/fixture_resolver.py`.

Spec 5187a732 moved the resolver out of `tests/` and said no copy may stay behind.
A dead copy at `tests/fixtures/_resolver.py` survived for weeks with five docs still
pointing at it, so a reader could edit the copy that nothing runs. This pins the
copy gone and every reference pointed at the shipped module.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
THIS = Path(__file__).resolve()
OLD_PATHS = ("tests.fixtures._resolver", "tests/fixtures/_resolver.py")
SCANNED_DIRS = ("apps", "tests", "scripts")
SKIPPED_DIRS = frozenset({"node_modules", "__pycache__", ".svelte-kit", "build", "dist"})


def _sources() -> list[Path]:
    """Python and Markdown files under the scanned directories, symlinks not followed."""
    found: list[Path] = []
    for top in SCANNED_DIRS:
        for root, dirs, files in os.walk(REPO / top):
            dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS and not d.startswith(".")]
            found.extend(Path(root) / name for name in files if name.endswith((".py", ".md")))
    return found


def test_the_tests_copy_is_gone_and_the_shipped_module_imports() -> None:
    """[if] the single-owner test runs [then] tests/fixtures/_resolver.py is absent and the shipped fixture_path imports, [else stop]."""
    assert not (REPO / "tests" / "fixtures" / "_resolver.py").exists()
    from apps.sync.usb.pioneer.fixture_resolver import fixture_path

    assert callable(fixture_path)


def test_nothing_points_at_the_old_resolver_path() -> None:
    """[if] apps, tests, scripts and tests/README.md are scanned for the old resolver path [then] none name it, this file excepted, [else stop]."""
    sources = _sources()
    assert REPO / "tests" / "README.md" in sources
    stale = [
        path.relative_to(REPO).as_posix()
        for path in sources
        if path.resolve() != THIS
        and any(old in path.read_text(encoding="utf-8", errors="replace") for old in OLD_PATHS)
    ]
    assert stale == [], f"still pointing at the deleted tests copy of the resolver: {stale}"
