"""The title-fix eval sets are rows of the owner's library: never tracked (rule R14), verified when present locally."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import title_fix_eval


def _git() -> str:
    """Git by resolved path, never a bare name another program on PATH could shadow."""
    resolved = shutil.which("git")
    if resolved is None:
        raise RuntimeError("git is not on PATH; the fixture guard cannot run")
    return resolved


def tracked_owner_library_paths(root: Path, fixtures_dir: Path) -> list[str]:
    """Every file git tracks under the eval's real fixture directory (default, configured, or the old tests/ home)."""
    candidates = [fixtures_dir, root / "tests" / "fixtures" / "title_fix"]
    relative = [
        str(c.resolve().relative_to(root.resolve())) for c in candidates if c.resolve().is_relative_to(root.resolve())
    ]
    if not relative:
        return []
    listed = subprocess.run([_git(), "ls-files", "--", *relative], capture_output=True, text=True, check=True, cwd=root)
    return listed.stdout.split()


@pytest.mark.requirement("TFIX-07")
def test_the_owner_library_fixture_sets_are_not_in_the_tracked_tree() -> None:
    """[if] a labelled owner-library set is tracked where the eval reads it [then] this fails (rule R14), [else stop]."""
    tracked = tracked_owner_library_paths(title_fix_eval.ROOT, title_fix_eval.FIXTURES)
    assert tracked == [], f"owner-library rows are committed: {tracked}"
    assert not str(title_fix_eval.FIXTURES.resolve()).startswith(str((title_fix_eval.ROOT / "tests").resolve())), (
        "if the default fixture directory is under tests then the private sets would be committed again"
    )


@pytest.mark.requirement("TFIX-07")
def test_the_guard_sees_a_tracked_set_at_the_real_fixture_directory(tmp_path: Path) -> None:
    """[if] a set is tracked in the configured fixture directory [then] the guard lists it, [else stop]."""
    subprocess.run([_git(), "init", "-q"], check=True, cwd=tmp_path)
    fixtures = tmp_path / "data" / "private" / "title_fix"
    fixtures.mkdir(parents=True)
    (fixtures / "cases.json").write_text("[]", encoding="utf-8")
    assert tracked_owner_library_paths(tmp_path, fixtures) == [], "control: an untracked set must not be listed"
    subprocess.run([_git(), "add", "-f", "data/private/title_fix/cases.json"], check=True, cwd=tmp_path)
    assert tracked_owner_library_paths(tmp_path, fixtures) == ["data/private/title_fix/cases.json"], (
        "if a tracked set at the default location is not listed then committing a real fixture there passes the guard"
    )


@pytest.mark.requirement("TFIX-07")
def test_private_fixture_sets_verify_against_their_manifest_when_present() -> None:
    """[if] the private owner-library sets drift from their manifest [then] loading any of them exits, [else stop]."""
    if not title_fix_eval.FIXTURES.is_dir():
        pytest.skip(
            f"the owner-library sets are private and absent here ({title_fix_eval.FIXTURES}); CI never has them"
        )
    for name in title_fix_eval.SETS:
        title_fix_eval._load_set(name)
