"""Shared helpers for resolve-generated-conflicts tests (issue #11026 split)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import build_reqs_json
from scripts.resolve_generated_conflicts import REQS_JSON, REQUIREMENTS

REAL_CHECKOUT_REQS = build_reqs_json.OUTPUT
REAL_CHECKOUT_SOURCE = build_reqs_json.SOURCE
REAL_CHECKOUT_ROOT = build_reqs_json.REPO_ROOT

_FIXTURE_REQS = """\
# Requirements: sample

## v1 Requirements

### Reconciliation (RECON)

- [x] **RECON-01** (shipped Phase 1): Describe RECON-01.

## v2 Requirements

## Out of Scope

| Feature | Reason |
|---------|--------|
| Audio DSP | Out of scope one |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| RECON-01 | Phase 1 | ✓ Shipped |
"""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )


def _require_git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    result = _git(repo, *args)
    assert result.returncode == 0, result.stderr
    return result


def _commit(repo: Path, message: str) -> None:
    _require_git(repo, "add", ".")
    _require_git(repo, "commit", "-m", message)


def _conflicted(repo: Path) -> list[str]:
    out = _git(repo, "diff", "--name-only", "--diff-filter=U", "-z")
    assert out.returncode == 0
    return [p for p in out.stdout.split("\0") if p]


def _new_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "resolver"
    repo.mkdir()
    _require_git(repo, "init", "--initial-branch", "main")
    _require_git(repo, "config", "user.name", "Resolver Test")
    _require_git(repo, "config", "user.email", "resolver@example.test")
    (repo / ".planning").mkdir(parents=True)
    (repo / ".planning" / "debt").mkdir(parents=True)
    return repo


def _write_reqs_fixture(repo: Path, extra_bullet: str = "") -> None:
    text = _FIXTURE_REQS
    if extra_bullet:
        needle = "- [x] **RECON-01** (shipped Phase 1): Describe RECON-01.\n"
        text = text.replace(needle, needle + extra_bullet + "\n")
    (repo / REQUIREMENTS).write_text(text, encoding="utf-8")
    saved = (build_reqs_json.REPO_ROOT, build_reqs_json.SOURCE, build_reqs_json.OUTPUT)
    build_reqs_json.REPO_ROOT = repo
    build_reqs_json.SOURCE = repo / REQUIREMENTS
    build_reqs_json.OUTPUT = repo / REQS_JSON
    try:
        payload = build_reqs_json._build_payload()
        build_reqs_json._write_output(payload)
    finally:
        build_reqs_json.REPO_ROOT, build_reqs_json.SOURCE, build_reqs_json.OUTPUT = saved


def _fresh_build(repo: Path) -> str:
    saved = (build_reqs_json.REPO_ROOT, build_reqs_json.SOURCE, build_reqs_json.OUTPUT)
    build_reqs_json.REPO_ROOT = repo
    build_reqs_json.SOURCE = repo / REQUIREMENTS
    build_reqs_json.OUTPUT = repo / REQS_JSON
    try:
        return build_reqs_json._serialize(build_reqs_json._build_payload())
    finally:
        build_reqs_json.REPO_ROOT, build_reqs_json.SOURCE, build_reqs_json.OUTPUT = saved


def _checkout_reqs_snapshot() -> bytes | None:
    """Bytes of the real checkout's generated reqs.json, or None when no earlier step built it."""
    return REAL_CHECKOUT_REQS.read_bytes() if REAL_CHECKOUT_REQS.exists() else None


def _assert_checkout_reqs_unchanged(before: bytes | None) -> None:
    assert build_reqs_json.REPO_ROOT == REAL_CHECKOUT_ROOT
    assert build_reqs_json.SOURCE == REAL_CHECKOUT_SOURCE
    assert build_reqs_json.OUTPUT == REAL_CHECKOUT_REQS
    after = _checkout_reqs_snapshot()
    assert after == before
