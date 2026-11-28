"""Ancestry warning of the hot fix (scripts/hotfix_ancestry.py, fake git, no real repo).

[if] the installed base is not an ancestor of HEAD [then] the hot fix warns and lists what it removes, [else stop].
"""

from __future__ import annotations

import pytest

from scripts import hotfix_installed_app
from scripts.hotfix_ancestry import AncestryError, ancestry_warning, removed_commits

pytestmark = pytest.mark.requirement("DEVLOOP-17001")

BASE, HEAD = "b" * 40, "h" * 40
TWO_COMMITS = "1111111 fix(deck): keep the loop on reload\n2222222 fix(fx): clamp the echo tail\n"


class FakeGit:
    def __init__(self, merge_base_rc: int, log_rc: int = 0, log_out: str = TWO_COMMITS) -> None:
        self.replies = {"merge-base": (merge_base_rc, ""), "log": (log_rc, log_out)}
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str) -> tuple[int, str]:
        self.calls.append(args)
        return self.replies[args[0]]


def test_not_ancestor_lists_both_commits_under_one_warn_line() -> None:
    """[if] base is not an ancestor and head..base holds two commits [then] one [WARN] line and both entries, [else stop]."""
    git = FakeGit(merge_base_rc=1)
    removed = removed_commits(BASE, HEAD, git)
    assert removed == ["1111111 fix(deck): keep the loop on reload", "2222222 fix(fx): clamp the echo tail"]
    assert git.calls == [("merge-base", "--is-ancestor", BASE, HEAD), ("log", "--oneline", f"{HEAD}..{BASE}")]
    lines = ancestry_warning(removed).splitlines()
    assert [line for line in lines if line.startswith("[WARN]")] == [lines[0]]
    assert "not an ancestor" in lines[0]
    assert lines[1:] == [f"  {entry}" for entry in removed]


def test_ancestor_returns_nothing_and_skips_log() -> None:
    """[if] base is an ancestor of head [then] no list and no git log call, [else stop]."""
    git = FakeGit(merge_base_rc=0)
    assert removed_commits(BASE, HEAD, git) == []
    assert [call[0] for call in git.calls] == ["merge-base"]


def test_merge_base_error_raises() -> None:
    """[if] merge-base exits with neither 0 nor 1 [then] AncestryError, never a guess, [else stop]."""
    with pytest.raises(AncestryError, match="exit 128"):
        removed_commits(BASE, HEAD, FakeGit(merge_base_rc=128))


def test_log_error_raises() -> None:
    """[if] the git log of the removed commits fails [then] AncestryError, [else stop]."""
    with pytest.raises(AncestryError, match="git log"):
        removed_commits(BASE, HEAD, FakeGit(merge_base_rc=1, log_rc=128))


def test_warning_without_commits_is_a_caller_bug() -> None:
    """[if] ancestry_warning gets an empty list [then] ValueError, [else stop]."""
    with pytest.raises(ValueError):
        ancestry_warning([])


def test_run_call_site_prints_and_does_not_refuse(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the warning prints [then] the call site returns normally (no refusal), [else stop]."""
    monkeypatch.setattr(hotfix_installed_app, "_git_rc", FakeGit(merge_base_rc=1))
    assert hotfix_installed_app._warn_if_base_not_ancestor(BASE, HEAD) is None
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("[WARN]") and "not an ancestor" in out[0]
    assert out[1:] == ["  1111111 fix(deck): keep the loop on reload", "  2222222 fix(fx): clamp the echo tail"]


def test_run_call_site_silent_when_ancestor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] base is an ancestor of head [then] the call site prints nothing, [else stop]."""
    monkeypatch.setattr(hotfix_installed_app, "_git_rc", FakeGit(merge_base_rc=0))
    hotfix_installed_app._warn_if_base_not_ancestor(BASE, HEAD)
    assert capsys.readouterr().out == ""


def test_run_call_site_wraps_git_error_as_hotfix_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] git cannot answer the ancestry question [then] the run fails with HotfixError, [else stop]."""
    monkeypatch.setattr(hotfix_installed_app, "_git_rc", FakeGit(merge_base_rc=128))
    with pytest.raises(hotfix_installed_app.HotfixError):
        hotfix_installed_app._warn_if_base_not_ancestor(BASE, HEAD)
