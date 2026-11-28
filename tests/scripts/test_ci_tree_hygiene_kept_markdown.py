"""Tree hygiene fails a pull request whose kept markdown names a withheld path (#15952).

[if] kept markdown (root `*.md`, `docs/**`) names a withheld path [then] problems() names file and line, main() exits 1, [else stop].

Kept markdown excludes `docs/threads/`.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import ci_tree_hygiene
from scripts.oss_kept_markdown import kept_markdown_findings

pytestmark = pytest.mark.requirement("CIPAR-12807")

REPO = Path(__file__).resolve().parents[2]


def _repo(root: Path, files: dict[str, bytes]) -> Path:
    git = shutil.which("git")
    assert git, "git is not on PATH"
    subprocess.run([git, "init", "-q", str(root)], check=True)
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    subprocess.run([git, "-C", str(root), "add", "-A"], check=True)
    return root


@pytest.fixture
def only_kept_markdown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the whole-tree checks: a temp repo trips their 1000-path and 50-entry controls."""
    monkeypatch.setattr(ci_tree_hygiene, "tracked_paths", lambda root: [])
    monkeypatch.setattr(ci_tree_hygiene, "filetree_listed", lambda root: set())
    for name in ("new_tracked_ignored", "stale_tracked_ignored_baseline"):
        monkeypatch.setattr(ci_tree_hygiene, name, lambda root: [])
    for name in ("filetree_missing_top_level", "filetree_missing_mapped", "filetree_stale"):
        monkeypatch.setattr(ci_tree_hygiene, name, lambda entries, listed: [])


@pytest.fixture
def leaky_repo(tmp_path: Path) -> Path:
    return _repo(tmp_path, {"private-path-redacted": b"# a\n", "private-path-redacted": b"# ops\n\nsee private-path-redacted\n"})


@pytest.mark.usefixtures("only_kept_markdown")
def test_kept_doc_naming_a_spec_is_one_problem_line(leaky_repo: Path) -> None:
    """[if] private-path-redacted names a spec on line 3 [then] one problem line names private-path-redacted:3, [else stop]."""
    found = ci_tree_hygiene.problems(leaky_repo)
    assert len(found) == 1, found
    assert "kept markdown names a withheld path" in found[0]
    assert "private-path-redacted:3:" in found[0]


@pytest.mark.usefixtures("only_kept_markdown")
def test_main_exits_1_on_a_kept_markdown_finding(
    leaky_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the tree has a kept-markdown finding [then] main() prints an ::error line and exits 1, [else stop]."""
    monkeypatch.setattr(ci_tree_hygiene, "REPO", leaky_repo)
    assert ci_tree_hygiene.main() == 1
    out = capsys.readouterr().out
    assert "::error title=tree hygiene::" in out
    assert "private-path-redacted:3" in out


@pytest.mark.usefixtures("only_kept_markdown")
def test_reference_only_in_withheld_markdown_is_not_a_problem(tmp_path: Path) -> None:
    """[if] only withheld markdown (specs/, docs/threads/) names a withheld path [then] no problem, [else stop]."""
    repo = _repo(
        tmp_path,
        {
            "private-path-redacted": b"see private-path-redacted\n",
            "docs/threads/t.md": b"see private-path-redacted\n",
            "private-path-redacted": b"# clean\n",
        },
    )
    assert ci_tree_hygiene.problems(repo) == []


def test_kept_markdown_findings_skips_binary_and_non_utf8(tmp_path: Path) -> None:
    """[if] a kept .md holds NUL bytes or is not UTF-8 [then] it yields no finding, [else stop]."""
    repo = _repo(
        tmp_path,
        {"private-path-redacted": b"# a\n", "docs/bin.md": b"private-path-redacted\0", "docs/latin.md": b"private-path-redacted \xff"},
    )
    assert kept_markdown_findings(repo) == []


def test_tree_hygiene_imports_only_the_standard_library() -> None:
    """[if] scripts.ci_tree_hygiene needs a site-packages import [then] the runner's python3 fails, [else stop]."""
    subprocess.run([sys.executable, "-S", "-c", "import scripts.ci_tree_hygiene"], cwd=REPO, check=True)
