"""Shared types, constants and claim-key logic for main-red repair claims."""

from __future__ import annotations

import hashlib
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from scripts.ci_main_red import CACHE_PATH as MAIN_RED_CACHE
from scripts.ci_main_red import MainRed

DEFAULT_CLAIM_DIR = MAIN_RED_CACHE.parent
LEASE_S = 3 * 3600.0
LINE_PREFIX = "[main-red-repair-claim]"

EXIT_HELD = 1
EXIT_PRECONDITION = 2
EXIT_ERROR = 3

GITHUB_CLAIM_MARKER = "<!-- main-red-repair-claim v1 -->"
GITHUB_RELEASE_MARKER = "<!-- main-red-repair-release v1 -->"
DEFAULT_REPO = "maintainer/music-dj-tools"

_GH_RUN: Callable[[list[str]], str] | None = None
_CLI_CLAIM_DIR: Path | None = None


class GithubCoordinationError(RuntimeError):
    """GitHub-backed coordination was required but could not complete."""


class UnsupportedCoordModeError(ValueError):
    """``OPENDJ_MAIN_RED_REPAIR_COORD`` is not a supported mode."""


@dataclass(frozen=True)
class ClaimRecord:
    main_sha: str
    identities_key: str
    owner: str
    claimed_at_unix: float
    identities: tuple[str, ...]


def set_gh_runner(run: Callable[[list[str]], str] | None) -> None:
    """Test seam: replace ``gh`` subprocess calls (production passes ``None``)."""
    global _GH_RUN
    _GH_RUN = run


def get_gh_runner() -> Callable[[list[str]], str] | None:
    return _GH_RUN


def reset_cli_claim_dir() -> None:
    """Test seam: clear a one-shot ``--claim-dir`` override."""
    global _CLI_CLAIM_DIR
    _CLI_CLAIM_DIR = None


def set_cli_claim_dir(claim_dir: Path | None) -> None:
    global _CLI_CLAIM_DIR
    _CLI_CLAIM_DIR = claim_dir


def resolve_claim_dir(claim_dir: Path | None = None) -> Path:
    if claim_dir is not None:
        return claim_dir.expanduser()
    if _CLI_CLAIM_DIR is not None:
        return _CLI_CLAIM_DIR
    env = os.environ.get("OPENDJ_CI_WATCH_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return DEFAULT_CLAIM_DIR


def claim_file_paths(claim_dir: Path | None = None) -> tuple[Path, Path]:
    base = resolve_claim_dir(claim_dir)
    return base / "main-red-repair-claim.json", base / "main-red-repair-claim.lock"


def identities_key(identities: frozenset[str]) -> str:
    payload = "\n".join(sorted(identities)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def main_is_red(red: MainRed) -> bool:
    return bool(red.identities or red.failed_job_names or red.unreadable_job_names)


def claim_label_tokens(red: MainRed) -> frozenset[str]:
    tokens: set[str] = set()
    for identity in red.identities:
        tokens.add(f"id:{identity}")
    all_jobs = red.failed_job_names | red.unreadable_job_names
    for job in all_jobs:
        tokens.add(f"jobname:{job}")
    for job in red.failed_job_names:
        tokens.add(f"job:{job}")
    for job in red.unreadable_job_names:
        tokens.add(f"unreadable:{job}")
    return frozenset(tokens)


def claim_key(red: MainRed) -> str:
    """Stable lock key for the current main-red baseline (all failure categories)."""
    tokens = claim_label_tokens(red)
    payload = "\n".join(sorted(tokens)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def claim_labels(red: MainRed) -> tuple[str, ...]:
    return tuple(sorted(claim_label_tokens(red)))


def claim_overlap(existing: ClaimRecord, baseline: MainRed) -> frozenset[str]:
    return frozenset(existing.identities) & frozenset(claim_labels(baseline))


def claims_conflict(existing: ClaimRecord, baseline: MainRed) -> bool:
    if claim_overlap(existing, baseline):
        return True
    return existing.identities_key == claim_key(baseline)


def claim_slot_key(record: ClaimRecord) -> tuple[str, str]:
    return record.owner, record.identities_key


def record_to_payload(record: ClaimRecord) -> dict[str, object]:
    return asdict(record)


def record_from_payload(raw: dict[str, object]) -> ClaimRecord:
    from typing import cast

    claimed_at = raw["claimed_at_unix"]
    identities_raw = raw["identities"]
    return ClaimRecord(
        main_sha=str(raw["main_sha"]),
        identities_key=str(raw["identities_key"]),
        owner=str(raw["owner"]),
        claimed_at_unix=float(claimed_at) if isinstance(claimed_at, (int, float)) else float(str(claimed_at)),
        identities=tuple(str(x) for x in cast(list[object], identities_raw)),
    )


def lease_expired(record: ClaimRecord, now: float) -> bool:
    return now - record.claimed_at_unix >= LEASE_S
