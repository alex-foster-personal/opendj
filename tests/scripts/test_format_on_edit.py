"""[if] an agent edits a file the ratified formatters own [then] the PostToolUse hook formats just that file, [else stop].

`scripts/format_on_edit.py` reads a Claude Code PostToolUse payload on stdin and formats
`tool_input.file_path` with its pinned formatter (issue #4456 part 9). Each test builds a throwaway
repository and runs the real formatter; one that is not installed skips its tests, and shfmt downloads
are blocked so no test reaches the network.

Regression lines:
  - if a new or formatted-at-HEAD .py file is left unformatted after the hook then broken
  - if the hook reformats a file whose HEAD version is unformatted (the part 6 backlog) then broken
  - if a path outside the repo, a missing file or a Markdown file is touched or errors then broken
  - if a formatter failure (parse error) exits 0 or prints nothing on stderr then broken
  - if a malformed payload exits 0 then broken
  - if a shell script or a frontend source is not formatted by its pinned formatter then broken
"""

from __future__ import annotations

import json
import urllib.error
from pathlib import Path

import pytest

from scripts import format_on_edit, format_proof_shell
from tests.quality.format_proof_repo import commit_files
from tests.scripts.test_format_check_changed import (
    CLEAN_PY,
    CLEAN_SH,
    UGLY_PY,
    UGLY_SH,
    _frontend_repo,
    make_repo,
    needs_prettier,
    needs_shfmt,
    needs_uv,
)

pytestmark = [pytest.mark.requirement("OPS-8960d")]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_download(url: str) -> bytes:
        raise urllib.error.URLError("tests never download shfmt")

    monkeypatch.setattr(format_proof_shell, "_download", no_download)


def _hook(repo: Path, file_path: str | Path) -> int:
    payload = {"hook_event_name": "PostToolUse", "tool_name": "Edit", "tool_input": {"file_path": str(file_path)}}
    return format_on_edit.main(json.dumps(payload), repo=repo)


@needs_uv
def test_a_new_python_file_is_formatted(repo: Path) -> None:
    (repo / "new.py").write_text(UGLY_PY)
    assert _hook(repo, repo / "new.py") == 0
    assert (repo / "new.py").read_text() == CLEAN_PY


@needs_uv
def test_a_relative_path_to_a_formatted_file_is_formatted(repo: Path) -> None:
    commit_files(repo, {"pkg/a.py": CLEAN_PY}, "formatted")
    (repo / "pkg/a.py").write_text(UGLY_PY)
    assert _hook(repo, "pkg/a.py") == 0
    assert (repo / "pkg/a.py").read_text() == CLEAN_PY


@needs_uv
def test_a_backlog_file_is_left_alone(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit_files(repo, {"hot.py": UGLY_PY}, "backlog")
    (repo / "hot.py").write_text(UGLY_PY + "y=2\n")
    assert _hook(repo, repo / "hot.py") == 0
    assert (repo / "hot.py").read_text() == UGLY_PY + "y=2\n"
    assert "backlog hot.py" in capsys.readouterr().err


def test_outside_missing_and_unowned_paths_are_no_ops(repo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere.py"
    outside.write_text(UGLY_PY)
    (repo / "notes.md").write_text("x=1\n")
    assert _hook(repo, outside) == 0
    assert _hook(repo, repo / "missing.py") == 0
    assert _hook(repo, repo / "notes.md") == 0
    assert outside.read_text() == UGLY_PY and (repo / "notes.md").read_text() == "x=1\n"


@needs_uv
def test_a_parse_error_is_reported_and_exits_non_zero(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (repo / "broken.py").write_text("def f(:\n")
    assert _hook(repo, repo / "broken.py") == format_on_edit.EXIT_FORMATTER_ERROR
    assert "[format-on-edit] ERROR" in capsys.readouterr().err


def test_a_malformed_payload_exits_non_zero(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert format_on_edit.main('{"tool_input": {}}', repo=repo) == format_on_edit.EXIT_FORMATTER_ERROR
    assert "tool_input.file_path" in capsys.readouterr().err


@needs_shfmt
def test_a_shell_script_is_formatted(repo: Path) -> None:
    (repo / "bin").mkdir()
    (repo / "bin/tool").write_text(UGLY_SH)
    assert _hook(repo, repo / "bin/tool") == 0
    assert (repo / "bin/tool").read_text() == CLEAN_SH


@needs_prettier
def test_a_frontend_source_is_formatted_and_an_ignored_one_is_not(repo: Path) -> None:
    _frontend_repo(repo)
    src = repo / "apps/webui/frontend/src"
    src.mkdir(parents=True)
    (src / "a.ts").write_text('const a = "x"\n')
    (src / "generated.ts").write_text('const a = "x"\n')
    assert _hook(repo, src / "a.ts") == 0
    assert _hook(repo, src / "generated.ts") == 0
    assert (src / "a.ts").read_text() == "const a = 'x';\n"
    assert (src / "generated.ts").read_text() == 'const a = "x"\n'
