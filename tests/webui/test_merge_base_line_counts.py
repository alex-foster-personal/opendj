"""Real-Git coverage for batched merge-base line counts."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.webui import merge_base_line_counts as batch


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True)
    # Local attributes keep CRLF fixture bytes intact under any global Git config.
    (tmp_path / ".gitattributes").write_text("* -text\n", encoding="utf-8", newline="")
    return tmp_path


def _commit(repo: Path, files: dict[str, bytes]) -> None:
    for rel, content in files.items():
        (repo / rel).write_bytes(content)
    subprocess.run(["git", "add", "--all"], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Line Count Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=",
            "commit",
            "--quiet",
            "-m",
            "fixture",
        ],
        cwd=repo,
        check=True,
    )


def _legacy_count(repo: Path, rel: str) -> int:
    result = subprocess.run(
        ["git", "show", f"HEAD:{rel}"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return len(result.stdout.splitlines()) if result.returncode == 0 else 0


def test_three_empty_and_absent(repo: Path) -> None:
    """Three lines, empty files and absent paths retain their original counts."""
    _commit(repo, {"a.py": b"one\ntwo\nthree\n", "b.py": b""})
    assert batch.line_counts_at("HEAD", ["a.py", "b.py", "c.py"], repo) == {
        "a.py": 3,
        "b.py": 0,
        "c.py": 0,
    }
    assert batch.line_counts_at("HEAD", ["b.py", "c.py"], repo) == {"b.py": 0, "c.py": 0}


def test_line_endings_and_limit_match_legacy(repo: Path) -> None:
    """Batch counts preserve splitlines semantics and the strict ratchet boundary."""
    files = {
        "blank.py": b"\n\n\n",
        "unterminated.py": b"one\ntwo",
        "crlf.py": b"one\r\ntwo\r\n",
        "with spaces.py": b"one\n",
        "at_limit.py": b"x\n" * 1500,
        "over_limit.py": b"x\n" * 1501,
        "[literal].py": b"one\ntwo\n",
        "l.py": b"not requested\n",
    }
    _commit(repo, files)
    rels = [rel for rel in files if rel != "l.py"]
    expected = {rel: _legacy_count(repo, rel) for rel in rels}
    actual = batch.line_counts_at("HEAD", rels, repo)
    assert actual == expected
    assert actual["blank.py"] == 3
    assert actual["at_limit.py"] == 1500
    assert actual["over_limit.py"] == 1501
    assert sum(count > 1500 for count in actual.values()) == sum(count > 1500 for count in expected.values()) == 1


@pytest.mark.skipif(os.name == "nt", reason="Windows filenames cannot contain colons or newlines")
def test_colon_and_newline_paths(repo: Path) -> None:
    """NUL framing preserves paths containing record delimiters."""
    _commit(repo, {"with:colon.py": b"one\ntwo\n", "with\nnewline.py": b"one\n"})
    assert batch.line_counts_at("HEAD", ["with:colon.py", "with\nnewline.py"], repo) == {
        "with:colon.py": 2,
        "with\nnewline.py": 1,
    }


def test_fifty_paths_start_one_git(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fifty requested paths use exactly one real Git subprocess."""
    _commit(repo, {"0.py": b"one\n", "1.py": b""})
    rels = [f"{index}.py" for index in range(50)]
    calls = []
    real_run = batch.run

    def counted_run(*args, **kwargs):
        calls.append((args, kwargs))
        return real_run(*args, **kwargs)

    monkeypatch.setattr(batch, "run", counted_run)
    assert batch.line_counts_at("HEAD", iter(rels), repo) == {rel: int(rel == "0.py") for rel in rels}
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == ["git", "--literal-pathspecs", "grep", "-z", "-c", "-e", "", "HEAD", "--", *rels]
    assert kwargs["cwd"] == repo


def test_empty_request_starts_no_git(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An empty iterable returns immediately without running Git."""

    def unexpected_run(*args, **kwargs):
        pytest.fail("Git must not run for an empty path request")

    monkeypatch.setattr(batch, "run", unexpected_run)
    assert batch.line_counts_at("HEAD", iter(()), repo) == {}


def test_invalid_revision_raises(repo: Path) -> None:
    """Git failures must not appear to be missing files."""
    _commit(repo, {"a.py": b"one\n"})
    with pytest.raises(subprocess.CalledProcessError) as caught:
        batch.line_counts_at("no-such-revision", ["a.py"], repo)
    assert caught.value.returncode not in (0, 1)
    assert caught.value.stderr


@pytest.mark.parametrize(
    "output",
    [
        b"HEAD:a.py",
        b"HEAD:a.py\0",
        b"HEAD:a.py\0bad\n",
        b"HEAD:a.py\0-1\n",
        b"OTHER:a.py\0" + b"1\n",
        b"HEAD:unknown.py\0" + b"1\n",
    ],
)
def test_malformed_output_raises(repo: Path, monkeypatch: pytest.MonkeyPatch, output: bytes) -> None:
    """A malformed dependency response fails instead of manufacturing zero counts."""

    def malformed_run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 0, stdout=output, stderr=b"")

    monkeypatch.setattr(batch, "run", malformed_run)
    with pytest.raises(ValueError):
        batch.line_counts_at("HEAD", ["a.py"], repo)
