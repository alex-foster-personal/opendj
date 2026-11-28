"""fragments_text_at reads every fragment of a commit in a bounded number of git calls.

One git show per fragment took the requirement-id step past its 5 minute job cap once
private-path-redacted held about 1,600 fragments (two commits read per PR).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import build_reqs_json


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    frag = tmp_path / build_reqs_json.FRAGMENTS_REL
    frag.mkdir(parents=True)
    (frag / "README.md").write_text("not a fragment\n", encoding="utf-8")
    for n in range(40):
        (frag / f"OJ-{1000 + n}.md").write_text(f"text {n}\nline two é\n", encoding="utf-8")
    (frag / "EMPTY-1.md").write_text("", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "fragments")
    return tmp_path


def _per_file_text(repo: Path) -> str:
    names = sorted(
        _git(repo, "ls-tree", "-r", "--name-only", "HEAD", "--", f"{build_reqs_json.FRAGMENTS_REL}/").splitlines()
    )
    return "\n".join(
        _git(repo, "show", f"HEAD:{n}") for n in names if n.endswith(".md") and not n.endswith("/README.md")
    )


def test_fragments_text_at_matches_per_file_reads_in_two_git_calls(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] fragments_text_at runs one git process per fragment [then] the requirement-id step overruns its job cap, [else stop]."""
    expected = _per_file_text(repo)
    calls: list[list[str]] = []
    real_run = subprocess.run

    def counting_run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(list(cmd))
        return real_run(cmd, *args, **kwargs)

    monkeypatch.chdir(repo)
    monkeypatch.setattr(build_reqs_json.subprocess, "run", counting_run)
    text, err = build_reqs_json.fragments_text_at("git", "HEAD")
    assert err == ""
    assert text == expected
    assert len(calls) <= 2, calls


def test_fragments_text_at_reports_an_unreadable_rev(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a missing rev reads as no fragments [then] new ids pass unchecked, [else stop]."""
    monkeypatch.chdir(repo)
    text, err = build_reqs_json.fragments_text_at("git", "no-such-rev")
    assert text is None
    assert "no-such-rev" in err
