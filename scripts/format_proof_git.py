from __future__ import annotations

import subprocess
from pathlib import Path

from scripts.format_proof_model import Result


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=check)


def _changed_entries(repo: Path, base: str, head: str) -> list[tuple[str, str, str, str]]:
    """(status, path, old mode, new mode) per changed file; a chmod-only change is status M."""
    out = _git(repo, "diff", "--raw", "--no-renames", "--no-abbrev", base, head).stdout
    entries: list[tuple[str, str, str, str]] = []
    for meta, path in (ln.split("\t", 1) for ln in out.splitlines() if ln):
        old_mode, new_mode, _, _, status = meta.lstrip(":").split()
        entries.append((status, path, old_mode, new_mode))
    return entries


def _blob(repo: Path, rev: str, path: str) -> bytes:
    """Raw bytes: only Python's own decode knows which of a file's lines its cookie may sit on."""
    return subprocess.run(["git", "-C", str(repo), "show", f"{rev}:{path}"], capture_output=True, check=True).stdout


def _blobs_or_unknown(repo: Path, base: str, head: str, path: str) -> tuple[bytes, bytes] | Result:
    """Both sides' bytes, or UNKNOWN. The diff said `M`, so both revs name the path; a failing `git show` means a
    blob this clone cannot read (partial or shallow clone, runner object store): not provable, not a crash."""
    from scripts import format_proof

    try:
        return format_proof._blob(repo, base, path), format_proof._blob(repo, head, path)
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.decode(errors="replace").strip() if exc.stderr else "(no stderr)"
        return Result(2, lines=[f"[format-proof] UNKNOWN {path}: git show exited {exc.returncode}: {stderr}"])
