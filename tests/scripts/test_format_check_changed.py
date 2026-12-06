"""[if] a PR changes a file its formatter would rewrite [then] the format check fails it, sparing backlog, [else stop].

`scripts/format_check_changed.py` is the CI job "format check (changed files)" (issue #4456 part 9). It
checks only the files a branch adds, modifies, renames or copies, with the pinned ruff, prettier and
shfmt, and SKIPs a file that was already unformatted at the merge-base, so the part 6 backlog never
fails a PR. Every test builds a throwaway repository and runs the real formatters; a formatter that is
not installed skips its tests, and shfmt downloads are blocked so no test reaches the network.

Regression lines:
  - if a new unformatted Python, shell or frontend file passes the check then broken
  - if a file formatted at the merge-base and unformatted at HEAD passes then broken
  - if a file unformatted at the merge-base too fails the PR, instead of a SKIP naming it, then broken
  - if a renamed backlog file is not followed to its base path then broken
  - if a file renamed into the frontend from outside it cannot be checked then broken
  - if a deleted file, a symlink, a binary or a Markdown file is checked then broken
  - if a file ruff or prettier cannot parse crashes the check instead of failing or skipping it then broken
  - if a formatter error other than a parse failure passes as clean then broken: it must be exit 2
  - if --write formats a backlog file, or leaves a failing file unformatted, then broken
  - if the FAIL output does not print the fix command then broken
  - if FORCE_COLOR in the environment (CI sets it) breaks the formatter output parsing then broken
  - if prettier is launched through the .bin shell shim, which Windows cannot execute, then broken
"""

from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest

from scripts import format_check_changed as fcc
from scripts import format_proof_shell
from scripts.format_proof_shell import CFG as SHELL_CFG
from tests.quality.format_proof_repo import commit_files, init_repo, run_git

pytestmark = [pytest.mark.requirement("OPS-8960b")]

ROOT = Path(__file__).resolve().parents[2]
REAL_FRONTEND = ROOT / fcc.CFG.FRONTEND
RUFF_PIN = next(
    line for line in (ROOT / fcc.CFG.RUFF_REQUIREMENTS).read_text().splitlines() if line.startswith("ruff==")
)
UGLY_PY = "x=1\n"
CLEAN_PY = "x = 1\n"
UGLY_SH = "#!/usr/bin/env bash\nif true; then\n  echo hi\nfi\n"
CLEAN_SH = "#!/usr/bin/env bash\nif true; then\n    echo hi\nfi\n"


def _pinned_shfmt() -> bool:
    binary = shutil.which("shfmt")
    if binary is None:
        return False
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=False).stdout.strip()
    return version == f"v{SHELL_CFG.SHFMT_VERSION}"


needs_uv = pytest.mark.skipif(shutil.which("uv") is None, reason="uv runs the pinned ruff")
needs_shfmt = pytest.mark.skipif(not _pinned_shfmt(), reason=f"shfmt v{SHELL_CFG.SHFMT_VERSION} not on PATH")
needs_prettier = pytest.mark.skipif(
    not (REAL_FRONTEND / "node_modules" / "prettier").exists(), reason="frontend node_modules not installed"
)


@pytest.fixture(autouse=True, params=["plain", "force-color"])
def offline(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Every test runs twice, once with FORCE_COLOR=1 as GitHub Actions runners set it."""
    if request.param == "force-color":
        monkeypatch.setenv("FORCE_COLOR", "1")

    def no_download(url: str) -> bytes:
        raise urllib.error.URLError("tests never download shfmt")

    monkeypatch.setattr(format_proof_shell, "_download", no_download)


def make_repo(tmp_path: Path) -> Path:
    """A trunk `main` with the ruff config and pin, and a branch `topic` checked out from it."""
    path = init_repo(tmp_path / "repo")
    pyproject = '[tool.ruff]\nline-length = 120\n[tool.ruff.format]\nexclude = ["*.md", ".planning/**"]\n'
    commit_files(path, {"pyproject.toml": pyproject, fcc.CFG.RUFF_REQUIREMENTS: RUFF_PIN + "\n"}, "init")
    run_git(path, "checkout", "-q", "-b", "topic")
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def _on_main(repo: Path, files: dict[str, str | bytes]) -> None:
    run_git(repo, "checkout", "-q", "main")
    commit_files(repo, files, "main side")
    run_git(repo, "checkout", "-q", "topic")
    run_git(repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "merge", "-q", "--no-edit", "main")


def _check(repo: Path) -> fcc.Report:
    return fcc.check(repo, "main")[1]


def _paths(changes: list[fcc.Change]) -> list[str]:
    return sorted(change.path for change in changes)


# ----- diff and classification (git only) ------------------------------------


def test_changed_files_drop_deleted_and_symlinks_and_follow_renames(repo: Path) -> None:
    _on_main(repo, {"old.py": "a = 1\n" * 20, "gone.py": CLEAN_PY})
    fork = run_git(repo, "rev-parse", "HEAD")
    run_git(repo, "mv", "old.py", "new.py")
    run_git(repo, "rm", "-q", "gone.py")
    (repo / "link.py").symlink_to("new.py")
    commit_files(repo, {"added.py": "added = 2\n"}, "topic edits")
    changes = {change.path: change.base_path for change in fcc.changed_files(repo, fork)}
    assert changes == {"new.py": "old.py", "added.py": None}


def test_deleted_working_copy_of_unowned_type_is_not_read(repo: Path) -> None:
    commit_files(repo, {"pnpm-lock.yaml": "lockfileVersion: '9.0'\n"}, "stray lockfile")
    (repo / "pnpm-lock.yaml").unlink()

    report = _check(repo)

    assert report.checked == {}
    assert report.failed == {}
    assert report.backlog == []


@pytest.mark.parametrize(
    ("path", "head", "kind"),
    [
        ("a.py", b"x = 1\n", "python"),
        ("stubs/a.pyi", b"x: int\n", "python"),
        ("apps/webui/frontend/src/a.ts", b"", "frontend"),
        ("apps/webui/frontend/src/A.svelte", b"", "frontend"),
        ("apps/webui/frontend/src/app.css", b"", None),
        ("apps/webui/frontend/helper.py", b"x = 1\n", None),
        ("scripts/a.sh", b"echo\n", "shell"),
        ("bin/deploy", b"#!/usr/bin/env bash\necho\n", "shell"),
        ("bin/notes", b"hello\n", None),
        ("README.md", b"# x\n", None),
        ("assets/logo.png", b"\x89PNG", None),
    ],
)
def test_kind_of_routes_each_path_to_its_formatter(path: str, head: bytes, kind: str | None) -> None:
    assert fcc.kind_of(path, head) == kind


def test_ruff_output_other_than_a_diagnostic_is_a_tool_error() -> None:
    proc = subprocess.CompletedProcess([], 2, b"x.py: io: No such file or directory (os error 2)\n", b"")
    with pytest.raises(fcc.ToolError):
        fcc._ruff_flagged(proc)


def test_prettier_exit_two_without_a_syntax_error_is_a_tool_error() -> None:
    proc = subprocess.CompletedProcess([], 2, b"", b"[error] Cannot find package 'prettier-plugin-svelte'\n")
    with pytest.raises(fcc.ToolError):
        fcc._prettier_flagged(proc)


# ----- Python, with the pinned ruff -------------------------------------------


@needs_uv
def test_new_unformatted_python_fails_and_prints_the_fix(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    commit_files(repo, {"pkg/new.py": UGLY_PY, "pkg/ok.py": CLEAN_PY, "notes.md": "x=1\n"}, "topic")
    report = _check(repo)
    assert _paths(report.failed["python"]) == ["pkg/new.py"]
    assert report.backlog == []
    fcc._print_report("f" * 40, report, in_actions=False)
    out = capsys.readouterr().out
    assert "[format-check] FAIL pkg/new.py" in out
    assert fcc.CFG.FIX_RECIPE in out and "ruff format --force-exclude -- pkg/new.py" in out


@needs_uv
def test_python_formatted_at_base_and_broken_at_head_fails(repo: Path) -> None:
    _on_main(repo, {"a.py": CLEAN_PY})
    commit_files(repo, {"a.py": UGLY_PY}, "topic")
    assert _paths(_check(repo).failed["python"]) == ["a.py"]


@needs_uv
def test_python_backlog_file_is_skipped_not_failed(repo: Path) -> None:
    _on_main(repo, {"hot.py": UGLY_PY})
    commit_files(repo, {"hot.py": UGLY_PY + "y=2\n"}, "topic edits a backlog file")
    report = _check(repo)
    assert report.failed == {}
    assert _paths(report.backlog) == ["hot.py"]


@needs_uv
def test_a_renamed_backlog_file_is_followed_to_its_base_path(repo: Path) -> None:
    body = "".join(f"value_{n}=1\n" for n in range(30))
    _on_main(repo, {"old_name.py": body})
    run_git(repo, "mv", "old_name.py", "new_name.py")
    commit_files(repo, {"new_name.py": body + "extra=1\n"}, "rename")
    report = _check(repo)
    assert report.failed == {} and _paths(report.backlog) == ["new_name.py"]


@needs_uv
def test_excluded_and_unparseable_python(repo: Path) -> None:
    _on_main(repo, {"broken_at_base.py": "def f(:\n"})
    commit_files(
        repo,
        {".planning/rec.py": UGLY_PY, "broken_at_base.py": "def f(:\n    pass\n", "broken_new.py": "def g(:\n"},
        "topic",
    )
    report = _check(repo)
    assert _paths(report.failed["python"]) == ["broken_new.py"]
    assert _paths(report.backlog) == ["broken_at_base.py"]


@needs_uv
def test_write_formats_only_the_failing_files(repo: Path) -> None:
    _on_main(repo, {"hot.py": UGLY_PY})
    commit_files(repo, {"hot.py": UGLY_PY + "y=2\n", "mine.py": UGLY_PY}, "topic")
    report = _check(repo)
    fcc.write(repo, "python", _paths(report.failed["python"]))
    assert (repo / "mine.py").read_text() == CLEAN_PY
    assert (repo / "hot.py").read_text() == UGLY_PY + "y=2\n"


# ----- shell, with the pinned shfmt -------------------------------------------


@needs_shfmt
def test_shell_new_fails_backlog_skips_and_unparseable_base_is_backlog(repo: Path) -> None:
    posix_arrays = "#!/bin/sh\nx=(a b)\n"
    _on_main(repo, {"scripts/hot.sh": UGLY_SH, "scripts/arrays.sh": posix_arrays})
    commit_files(
        repo,
        {
            "scripts/hot.sh": UGLY_SH + "echo more\n",
            "scripts/arrays.sh": posix_arrays + "echo y\n",
            "scripts/new.sh": UGLY_SH,
            "scripts/clean.sh": CLEAN_SH,
            "bin/tool": UGLY_SH,
        },
        "topic",
    )
    report = _check(repo)
    assert _paths(report.failed["shell"]) == ["bin/tool", "scripts/new.sh"]
    assert _paths(report.backlog) == ["scripts/arrays.sh", "scripts/hot.sh"]


def test_a_missing_shfmt_that_cannot_be_installed_is_a_tool_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    real_which = shutil.which
    monkeypatch.setattr(format_proof_shell.shutil, "which", lambda name: None if name == "shfmt" else real_which(name))
    monkeypatch.setattr(SHELL_CFG, "INSTALL_DIR", tmp_path / "empty-bin")
    commit_files(repo, {"scripts/new.sh": UGLY_SH}, "topic")
    with pytest.raises(fcc.ToolError, match="just shfmt-install"):
        _check(repo)


# ----- frontend, with the app's pinned prettier -------------------------------


def _frontend_repo(repo: Path) -> None:
    package = json.loads((REAL_FRONTEND / "package.json").read_text())
    files: dict[str, str | bytes] = {
        f"{fcc.CFG.FRONTEND}/package.json": json.dumps({"devDependencies": package["devDependencies"]}),
        f"{fcc.CFG.FRONTEND}/.prettierrc": (REAL_FRONTEND / ".prettierrc").read_text(),
        f"{fcc.CFG.FRONTEND}/.prettierignore": "src/generated.ts\n",
        ".gitignore": "node_modules\n",
    }
    _on_main(repo, files)
    (repo / fcc.CFG.FRONTEND / "node_modules").symlink_to(REAL_FRONTEND / "node_modules")


@needs_prettier
def test_frontend_new_fails_backlog_skips_ignored_and_unparseable(repo: Path) -> None:
    _frontend_repo(repo)
    src = f"{fcc.CFG.FRONTEND}/src"
    _on_main(repo, {f"{src}/hot.ts": 'const a = "x"\n', f"{src}/fine.ts": "const a = 'x';\n"})
    commit_files(
        repo,
        {
            f"{src}/hot.ts": 'const a = "x"\nconst b = "y"\n',
            f"{src}/fine.ts": 'const a = "x"\n',
            f"{src}/new.svelte": '<script>\nconst a = "x"\n</script>\n',
            f"{src}/broken.ts": "const = ;\n",
            f"{src}/generated.ts": 'const a = "x"\n',
            f"{src}/clean.ts": "const a = 'x';\n",
        },
        "topic",
    )
    report = _check(repo)
    assert _paths(report.failed["frontend"]) == [f"{src}/broken.ts", f"{src}/fine.ts", f"{src}/new.svelte"]
    assert _paths(report.backlog) == [f"{src}/hot.ts"]


@needs_prettier
def test_a_file_renamed_into_the_frontend_is_judged_by_the_frontend_config(repo: Path) -> None:
    _frontend_repo(repo)
    body = "".join(f'export const value{n} = "x"\n' for n in range(30))
    _on_main(repo, {"tools/helper.ts": body})
    (repo / fcc.CFG.FRONTEND / "src").mkdir(parents=True, exist_ok=True)
    run_git(repo, "mv", "tools/helper.ts", f"{fcc.CFG.FRONTEND}/src/helper.ts")
    commit_files(repo, {f"{fcc.CFG.FRONTEND}/src/helper.ts": body + 'export const extra = "y"\n'}, "move in")
    report = _check(repo)
    assert report.failed == {} and _paths(report.backlog) == [f"{fcc.CFG.FRONTEND}/src/helper.ts"]


@needs_prettier
def test_prettier_runs_through_node_and_its_js_entry_not_the_shell_shim() -> None:
    command = fcc.prettier_command(ROOT)
    assert Path(command[0]).name.startswith("node")
    assert command[1].endswith(".cjs") and ".bin" not in Path(command[1]).parts
    assert subprocess.run([*command, "--version"], capture_output=True, text=True, check=True).stdout.strip()
