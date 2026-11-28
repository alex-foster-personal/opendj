from __future__ import annotations

import importlib.util
import subprocess
import tokenize
from pathlib import Path

from scripts.format_proof_ast import (
    _comments_match,
    _docstrings_match,
    _read_side,
    _runs_a_shebang,
)
from scripts.format_proof_git import _blobs_or_unknown, _changed_entries, _git
from scripts.format_proof_model import CFG, Result
from scripts.format_proof_prettier import CFG as PRETTIER_CFG
from scripts.format_proof_prettier import is_prettier_path, prove_prettier
from scripts.format_proof_shell import is_shell_path, is_shell_source, prove_shell

REPO = Path(__file__).resolve().parents[1]


def _blob(repo: Path, rev: str, path: str) -> bytes:
    from scripts import format_proof

    return format_proof._blob(repo, rev, path)


def _structural_failure(entries: list[tuple[str, str, str, str]]) -> Result | None:
    """A FAIL when any file was added, deleted or chmod-ed: no layout change does that."""
    not_modified = [f"{status} {path}" for status, path, _, _ in entries if status != "M"]
    mode_changed = [f"{path} {old} -> {new}" for _, path, old, new in entries if old != new]
    lines = [f"[format-proof] FAIL not format-only, files added/deleted: {x}" for x in not_modified]
    lines += [f"[format-proof] FAIL not format-only, file mode changed: {x}" for x in mode_changed]
    return Result(1, lines=lines) if lines else None


def _split_by_prover(
    repo: Path, head: str, entries: list[tuple[str, str, str, str]]
) -> tuple[list[str], list[str], list[str], list[str]]:
    """(.py, frontend source, shell script paths, UNKNOWN lines for the rest); only regular files hold source."""
    regular = [(path, mode) for _, path, _, mode in entries if mode in CFG.REGULAR_FILE_MODES]
    py_paths = [path for path, _ in regular if path.endswith(".py")]
    fe_paths = [path for path, _ in regular if is_prettier_path(path)]
    sh_paths: list[str] = []
    unreadable: dict[str, str] = {}
    for path, _ in regular:
        if path in py_paths or path in fe_paths or not is_shell_path(path):
            continue
        try:
            head_bytes = _blob(repo, head, path)
        except subprocess.CalledProcessError as exc:
            stderr = exc.stderr.decode(errors="replace").strip() if exc.stderr else "(no stderr)"
            unreadable[path] = f"[format-proof] UNKNOWN {path}: git show exited {exc.returncode}: {stderr}"
            continue
        if is_shell_source(path, head_bytes):
            sh_paths.append(path)
    provable = set(py_paths) | set(fe_paths) | set(sh_paths)
    unprovable = [
        unreadable.get(path)
        or f"[format-proof] UNKNOWN {path} (mode {mode}): not a regular .py file, frontend source or shell script, "
        "so nothing can prove it"
        for _, path, _, mode in entries
        if path not in provable
    ]
    return py_paths, fe_paths, sh_paths, unprovable


def prove(repo: Path, base: str, head: str, frontend_dir: Path | None = None, install_shfmt: bool = False) -> Result:
    """Python by AST here; frontend sources by `format_proof_prettier` (this checkout's node_modules); shell by shfmt."""
    entries = _changed_entries(repo, base, head)
    structural_failure = _structural_failure(entries)
    if structural_failure:
        return structural_failure
    py_paths, fe_paths, sh_paths, unprovable = _split_by_prover(repo, head, entries)
    if not [*py_paths, *fe_paths, *sh_paths]:
        return Result(
            2,
            lines=[
                "[format-proof] UNKNOWN no .py file, frontend source or shell script changed; nothing was proven",
                *unprovable,
            ],
        )
    result = Result(0, files_checked=len(py_paths))
    for path in py_paths:
        blobs = _blobs_or_unknown(repo, base, head, path)
        if isinstance(blobs, Result):
            return blobs
        data_before, data_after = blobs
        if _runs_a_shebang(data_before) != _runs_a_shebang(data_after):
            result.exit_code = 1
            result.lines.append(f"[format-proof] FAIL {path}: the shebang moved on or off byte 0, where it runs")
            continue
        try:
            before, after = importlib.util.decode_source(data_before), importlib.util.decode_source(data_after)
            side_before, side_after = _read_side(before), _read_side(after)
        except (SyntaxError, UnicodeDecodeError, tokenize.TokenError) as exc:
            return Result(2, lines=[f"[format-proof] UNKNOWN {path} does not decode or parse: {exc}"])
        docs_before, docs_after = side_before.docstrings, side_after.docstrings
        if side_before.dump != side_after.dump or not _docstrings_match(docs_before, docs_after):
            result.exit_code = 1
            result.lines.append(f"[format-proof] FAIL {path}: AST differs, this is not a format-only change")
        elif not _comments_match(side_before.comments, side_after.comments):
            result.exit_code = 1
            result.lines.append(f"[format-proof] FAIL {path}: a comment was added, removed, reworded or moved")
        elif [doc.text for doc in docs_before] != [doc.text for doc in docs_after]:
            result.docstring_normalized += 1
    fe_ok = _merge_frontend_proof(repo, base, head, fe_paths, frontend_dir, result)
    sh_ok = _merge_shell_proof(repo, base, head, sh_paths, result, install_shfmt) if result.exit_code != 2 else ""
    return _finish(repo, base, head, result, bool(py_paths), [line for line in (fe_ok, sh_ok) if line], unprovable)


def _merge_frontend_proof(
    repo: Path, base: str, head: str, fe_paths: list[str], frontend_dir: Path | None, result: Result
) -> str:
    """Fold the prettier proof of fe_paths into result; an UNKNOWN replaces every line. Returns its OK line."""
    if not fe_paths:
        return ""
    read_blob = lambda rev, path: _blob(repo, rev, path)  # noqa: E731
    fe = prove_prettier(read_blob, base, head, fe_paths, frontend_dir or REPO / PRETTIER_CFG.FRONTEND)
    if fe.exit_code == 2:
        result.exit_code, result.lines = 2, fe.lines
        return ""
    result.exit_code = max(result.exit_code, fe.exit_code)
    result.lines.extend(fe.lines)
    return f"[format-proof] OK {fe.files_checked} frontend files are prettier@{fe.version}'s idempotent output"


def _merge_shell_proof(
    repo: Path, base: str, head: str, sh_paths: list[str], result: Result, install_shfmt: bool
) -> str:
    """Fold the shfmt proof of sh_paths into result; an UNKNOWN replaces every line. Returns its OK line."""
    if not sh_paths:
        return ""
    sh = prove_shell(lambda rev, path: _blob(repo, rev, path), base, head, sh_paths, install_shfmt)
    if sh.skipped:
        result.lines.extend(sh.lines)
        return ""
    if sh.exit_code == 2:
        result.exit_code, result.lines = 2, sh.lines
        return ""
    result.exit_code = max(result.exit_code, sh.exit_code)
    result.lines.extend(sh.lines)
    return (
        f"[format-proof] OK {sh.files_checked} shell scripts are layout-only, shfmt@{sh.version} "
        "-i 4 -ci output, heredocs byte-identical"
    )


def _finish(
    repo: Path, base: str, head: str, result: Result, any_python: bool, other_ok: list[str], unprovable: list[str]
) -> Result:
    """A proven range with any unprovable file is UNKNOWN; a clean one gets its OK lines."""
    if result.exit_code == 0 and unprovable:
        result.exit_code = 2
        result.lines.extend(unprovable)
    if result.exit_code == 0:
        result.lines.extend(_ok_lines(repo, base, head, result, any_python, other_ok))
    return result


def _ok_lines(repo: Path, base: str, head: str, result: Result, any_python: bool, other_ok: list[str]) -> list[str]:
    revs = f"base={_git(repo, 'rev-parse', base).stdout.strip()} head={_git(repo, 'rev-parse', head).stdout.strip()}"
    python_ok = (
        f"[format-proof] OK {result.files_checked} .py files AST-equal "
        f"({result.docstring_normalized} with a docstring ruff re-laid)"
    )
    return [f"{line}, {revs}" for line in ([python_ok] if any_python else []) + other_ok]
