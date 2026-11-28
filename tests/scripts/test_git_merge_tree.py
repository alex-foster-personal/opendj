"""The one shared `git merge-tree --write-tree` helper behind adr_check and build_reqs_json.

[if] merged_tree_sha disagrees with git's own merge tree, the two gates hold different copies, or a missing commit is not named with the deepen hint [then] the merge-ref gates judge a tree nobody merges, [else stop].
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import scripts.adr_check as adr_check
import scripts.build_reqs_json as build_reqs_json
from scripts.git_merge_tree import DEEPEN_HINT, git_rev_parse, git_stdout, merged_tree_sha


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


def _commit(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", name)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def two_clean_branches(tmp_path: Path) -> tuple[Path, str, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.test")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    base = _commit(repo, "base.txt", "base\n", "base")
    left = _commit(repo, "left.txt", "left\n", "left")
    _git(repo, "checkout", "-q", "-b", "other", base)
    right = _commit(repo, "right.txt", "right\n", "right")
    return repo, left, right


def _git_has_write_tree() -> bool:
    probe = subprocess.run(["git", "merge-tree", "-h"], capture_output=True, text=True, check=False)
    return "--write-tree" in probe.stdout + probe.stderr


def test_both_gates_import_the_one_shared_helper() -> None:
    """[if] adr_check and build_reqs_json are imported [then] they expose the same merged_tree_sha and DEEPEN_HINT objects, [else stop]."""
    assert adr_check.merged_tree_sha is build_reqs_json.merged_tree_sha is merged_tree_sha
    assert adr_check.DEEPEN_HINT == build_reqs_json.DEEPEN_HINT == DEEPEN_HINT
    assert DEEPEN_HINT == "git fetch --deepen=900 origin main"


@pytest.mark.skipif(not _git_has_write_tree(), reason="this git has no merge-tree --write-tree (needs 2.38+)")
def test_a_clean_merge_returns_the_tree_git_merge_tree_prints(two_clean_branches: tuple[Path, str, str]) -> None:
    """[if] two commits that merge cleanly are passed [then] merged_tree_sha returns the tree oid git merge-tree --write-tree prints, [else stop]."""
    repo, left, right = two_clean_branches
    expected = _git(repo, "merge-tree", "--write-tree", left, right).splitlines()[0]
    assert merged_tree_sha(left, right, repo) == expected


def test_a_commit_that_is_not_local_names_its_sha_and_the_deepen_hint(
    two_clean_branches: tuple[Path, str, str],
) -> None:
    """[if] a sha that is not a local commit is passed [then] RuntimeError names its first 12 characters and the deepen hint, [else stop]."""
    repo, left, _right = two_clean_branches
    missing = "1234567890ab" + "c" * 28
    with pytest.raises(RuntimeError) as refused:
        merged_tree_sha(left, missing, repo)
    assert missing[:12] in str(refused.value)
    assert "git fetch --deepen=900 origin main" in str(refused.value)


def test_git_stdout_returns_stdout_and_raises_on_a_failed_command(two_clean_branches: tuple[Path, str, str]) -> None:
    """[if] git_stdout runs a good and a bad git command [then] it returns stdout or raises naming the command, [else stop]."""
    repo, _left, right = two_clean_branches
    assert git_stdout(["rev-parse", "HEAD"], repo) == f"{right}\n"
    assert git_rev_parse("HEAD", repo) == right
    with pytest.raises(RuntimeError, match="git rev-parse no-such-ref-15752 failed rc="):
        git_stdout(["rev-parse", "no-such-ref-15752"], repo)
    assert build_reqs_json.git_rev_parse is adr_check.git_rev_parse is git_rev_parse
