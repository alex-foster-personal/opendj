"""Shared git helpers for the merge-ref gates (adr_check, adr_ref_freshness, build_reqs_json).

``git_stdout`` is the one run-and-raise wrapper (refactor scout #15752).

Both gates evaluate the tree a PR would produce if merged into main. The commit probe, the
merge-tree call and the error mapping lived in each script line for line (refactor scout #12129);
this is the one copy, moved verbatim.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

DEEPEN_HINT: str = "git fetch --deepen=900 origin main"


def git_stdout(args: list[str], repo_root: Path) -> str:
    """Run ``git *args`` in ``repo_root`` and return stdout; raise on a non-zero exit."""
    proc = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed rc={proc.returncode}: {proc.stderr.strip()}")
    return proc.stdout


def git_rev_parse(ref: str, repo_root: Path) -> str:
    return git_stdout(["rev-parse", ref], repo_root).strip()


def merged_tree_sha(base_sha: str, head_sha: str, repo_root: Path) -> str:
    for sha in (base_sha, head_sha):
        probe = subprocess.run(
            ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if probe.returncode != 0:
            raise RuntimeError(f"commit {sha[:12]} is not present locally. Run: {DEEPEN_HINT}")

    proc = subprocess.run(
        ["git", "merge-tree", "--write-tree", base_sha, head_sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode > 1:
        raise RuntimeError(f"git merge-tree --write-tree failed rc={proc.returncode}: {proc.stderr.strip()}")
    tree = proc.stdout.splitlines()[0].strip() if proc.stdout else ""
    if not tree:
        raise RuntimeError("git merge-tree --write-tree printed no tree oid")
    return tree
