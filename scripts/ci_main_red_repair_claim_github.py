"""GitHub issue-comment coordination for main-red repair claims."""

from __future__ import annotations

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from scripts.ci_main_red import MainRed
from scripts.gh_version_guard import check_min_version, parse_gh_version

from scripts.ci_main_red_repair_claim_config import (
    GITHUB_CLAIM_MARKER,
    GITHUB_RELEASE_MARKER,
    DEFAULT_REPO,
    ClaimRecord,
    GithubCoordinationError,
    UnsupportedCoordModeError,
    claim_key,
    claim_overlap,
    claim_slot_key,
    claims_conflict,
    get_gh_runner,
    lease_expired,
    record_from_payload,
    record_to_payload,
)
from scripts.ci_main_red_repair_claim_file import claim_lock, load_file_claims, remove_file_claims_for_owner
from scripts.ci_path_resolve import require_on_path


@lru_cache(maxsize=1)
def _gh_executable() -> str:
    return require_on_path("gh", GithubCoordinationError, "gh is not on PATH")


def _require_gh_ready() -> None:
    if get_gh_runner() is not None:
        return
    gh = _gh_executable()
    proc = subprocess.run([gh, "--version"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise GithubCoordinationError(
            f"`gh --version` failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip() or '<no output>'}"
        )
    check_min_version(parse_gh_version(proc.stdout))


def _gh_json(args: list[str]) -> str:
    gh_run = get_gh_runner()
    if gh_run is not None:
        return gh_run(args)
    _require_gh_ready()
    return subprocess.check_output([_gh_executable(), *args], text=True)


def _github_repo() -> str:
    return os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO).strip() or DEFAULT_REPO


def _gh_auth_reachable() -> bool:
    if os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"):
        return True
    try:
        gh = _gh_executable()
    except GithubCoordinationError:
        return False
    try:
        subprocess.run(
            [gh, "auth", "status"],
            capture_output=True,
            check=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def reset_gh_executable_cache() -> None:
    """Test seam: PATH changes after import must re-resolve ``gh``."""
    _gh_executable.cache_clear()


def coord_mode() -> str:
    raw = os.environ.get("OPENDJ_MAIN_RED_REPAIR_COORD", "auto").strip().lower()
    if raw in {"file", "github", "both"}:
        return raw
    if raw == "auto":
        if _gh_auth_reachable():
            return "both"
        return "file"
    raise UnsupportedCoordModeError(
        f"unsupported OPENDJ_MAIN_RED_REPAIR_COORD={raw!r} (expected auto, file, github, or both)"
    )


def _github_coord_required() -> bool:
    return coord_mode() in {"github", "both"}


def _resolve_github_issue_number() -> int | None:
    explicit = os.environ.get("OPENDJ_MAIN_RED_REPAIR_ISSUE", "").strip()
    if explicit:
        return int(explicit)
    if coord_mode() == "file":
        return None
    try:
        raw = _gh_json(
            [
                "issue",
                "list",
                "--repo",
                _github_repo(),
                "--label",
                "ci:trunk-red",
                "--state",
                "open",
                "--limit",
                "1",
                "--json",
                "number",
            ]
        )
        items = json.loads(raw)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError, ValueError) as exc:
        if _github_coord_required():
            raise GithubCoordinationError(f"failed to list ci:trunk-red issues: {exc}") from exc
        return None
    if not items:
        if _github_coord_required():
            raise GithubCoordinationError("no open issue with label ci:trunk-red")
        return None
    return int(items[0]["number"])


def require_github_issue() -> int:
    issue = _resolve_github_issue_number()
    if issue is None:
        raise GithubCoordinationError("GitHub coordination required but no ci:trunk-red issue is available")
    return issue


def flatten_github_pages(pages: object) -> list[dict[str, object]]:
    if not isinstance(pages, list):
        return []
    if not pages:
        return []
    if isinstance(pages[0], list):
        return [item for page in pages for item in page]  # type: ignore[misc]
    return pages  # type: ignore[return-value]


def _comment_sort_key(comment: dict[str, object]) -> tuple[str, int]:
    created = str(comment.get("created_at", ""))
    raw_id = comment.get("id")
    if isinstance(raw_id, int):
        comment_id = raw_id
    elif isinstance(raw_id, str):
        try:
            comment_id = int(raw_id)
        except ValueError:
            comment_id = 0
    else:
        comment_id = 0
    return created, comment_id


def parse_github_active_claims(comments: list[dict[str, object]]) -> list[tuple[int, ClaimRecord]]:
    """Return every live claim (comment id, record), one per owner and identities_key."""
    active: dict[tuple[str, str], tuple[int, ClaimRecord]] = {}
    for comment in sorted(comments, key=_comment_sort_key):
        body = str(comment.get("body") or "")
        comment_id = _comment_sort_key(comment)[1]
        if GITHUB_RELEASE_MARKER in body:
            owner_m = re.search(r"owner=([^\s]+)", body)
            if owner_m:
                released_owner = owner_m.group(1)
                active = {slot: pair for slot, pair in active.items() if slot[0] != released_owner}
            continue
        if GITHUB_CLAIM_MARKER not in body:
            continue
        payload_line = body.split(GITHUB_CLAIM_MARKER, 1)[-1].strip().splitlines()[0]
        try:
            record = record_from_payload(json.loads(payload_line))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        active[claim_slot_key(record)] = (comment_id, record)
    return list(active.values())


def parse_github_claim_thread(comments: list[dict[str, object]]) -> ClaimRecord | None:
    """Earliest comment id among active claims (legacy single-winner view)."""
    active = parse_github_active_claims(comments)
    if not active:
        return None
    _, winner = min(active, key=lambda pair: pair[0])
    return winner


def _load_github_comments(issue: int) -> list[dict[str, object]]:
    owner, repo = _github_repo().split("/", 1)
    try:
        raw = _gh_json(["api", f"repos/{owner}/{repo}/issues/{issue}/comments", "--paginate", "--slurp"])
        pages = json.loads(raw)
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        raise GithubCoordinationError(f"failed to load issue #{issue} comments: {exc}") from exc
    return flatten_github_pages(pages)


def load_github_active_claims(issue: int) -> list[tuple[int, ClaimRecord]]:
    return parse_github_active_claims(_load_github_comments(issue))


def load_active_remote_claims(now: float) -> list[ClaimRecord]:
    if coord_mode() == "file":
        return []
    issue = require_github_issue()
    active = load_github_active_claims(issue)
    return [record for _cid, record in active if not lease_expired(record, now)]


def post_github_claim(issue: int, record: ClaimRecord) -> None:
    owner, repo = _github_repo().split("/", 1)
    body = f"{GITHUB_CLAIM_MARKER}\n{json.dumps(record_to_payload(record), sort_keys=True)}"
    try:
        _gh_json(
            [
                "api",
                "-X",
                "POST",
                f"repos/{owner}/{repo}/issues/{issue}/comments",
                "-f",
                f"body={body}",
            ]
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GithubCoordinationError(f"failed to post GitHub claim: {exc}") from exc


def post_github_release(issue: int, owner: str) -> None:
    owner_name, repo = _github_repo().split("/", 1)
    body = f"{GITHUB_RELEASE_MARKER} owner={owner}"
    try:
        _gh_json(
            [
                "api",
                "-X",
                "POST",
                f"repos/{owner_name}/{repo}/issues/{issue}/comments",
                "-f",
                f"body={body}",
            ]
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise GithubCoordinationError(f"failed to post GitHub release: {exc}") from exc


def sync_github_claim(record: ClaimRecord) -> None:
    mode = coord_mode()
    if mode not in {"github", "both"}:
        return
    issue = require_github_issue()
    post_github_claim(issue, record)


def sync_github_release(owner: str) -> None:
    mode = coord_mode()
    if mode not in {"github", "both"}:
        return
    issue = require_github_issue()
    post_github_release(issue, owner)


def reconcile_github_claim_after_sync(
    owner: str,
    baseline: MainRed,
    *,
    claim_dir: Path | None,
    ts: float,
) -> tuple[bool, str]:
    """After posting a claim, re-read GitHub and yield if another host won the race."""
    from scripts.ci_main_red_repair_claim_config import LINE_PREFIX

    mode = coord_mode()
    if mode == "file":
        return True, ""
    issue = require_github_issue()
    active = load_github_active_claims(issue)
    overlapping = [
        (comment_id, record)
        for comment_id, record in active
        if not lease_expired(record, ts) and claims_conflict(record, baseline)
    ]
    if not overlapping:
        return True, ""
    winner_id, winner = min(overlapping, key=lambda pair: pair[0])
    if winner.owner == owner:
        return True, ""
    overlap = claim_overlap(winner, baseline)
    with claim_lock(claim_dir):
        if any(c.owner == owner for c in load_file_claims(claim_dir)):
            remove_file_claims_for_owner(owner, claim_dir)
    post_github_release(issue, owner)
    return (
        False,
        f"{LINE_PREFIX} held by {winner.owner} on GitHub for overlapping failures "
        f"({len(overlap)} shared); main {baseline.main_sha[:8]} identities_key={claim_key(baseline)}",
    )


def check_remote_conflict(
    existing: ClaimRecord,
    owner: str,
    baseline: MainRed,
    now: float,
) -> tuple[bool, str]:
    from scripts.ci_main_red_repair_claim_config import LINE_PREFIX

    if lease_expired(existing, now):
        return True, ""
    if not claims_conflict(existing, baseline):
        return True, ""
    if existing.owner == owner:
        return True, ""
    overlap = claim_overlap(existing, baseline)
    return (
        False,
        f"{LINE_PREFIX} held by {existing.owner} on GitHub for overlapping failures "
        f"({len(overlap)} shared); main {baseline.main_sha[:8]} identities_key={claim_key(baseline)}",
    )
