"""Claim try, release and status for main-red repair coordination."""

from __future__ import annotations

import time
from pathlib import Path

from scripts.ci_main_red import MainRed, cached_main_red

from scripts import ci_main_red_repair_claim_config as claim_config
from scripts.ci_main_red_repair_claim_config import (
    LINE_PREFIX,
    ClaimRecord,
    claim_key,
    claim_labels,
    claim_overlap,
    claims_conflict,
    lease_expired,
    main_is_red,
)
from scripts.ci_main_red_repair_claim_file import (
    claim_lock,
    load_file_claims,
    primary_file_claim,
    remove_file_claims_for_owner,
    upsert_file_claim,
)
from scripts.ci_main_red_repair_claim_github import (
    check_remote_conflict,
    coord_mode,
    load_active_remote_claims,
    load_github_active_claims,
    reconcile_github_claim_after_sync,
    require_github_issue,
    sync_github_claim,
    sync_github_release,
)


def _current_red() -> MainRed:
    return cached_main_red(cache_path=claim_config.MAIN_RED_CACHE)


def _matches_current(record: ClaimRecord, red: MainRed, now: float) -> bool:
    key = claim_key(red)
    return record.main_sha == red.main_sha and record.identities_key == key and not lease_expired(record, now)


def _format_claimed_message(owner: str, baseline: MainRed, key: str, takeover_note: str) -> str:
    note = f" takeover={takeover_note!r}" if takeover_note.strip() else ""
    n = len(baseline.identities) or len(baseline.failed_job_names | baseline.unreadable_job_names)
    return f"{LINE_PREFIX} claimed by {owner} at main {baseline.main_sha[:8]} identities_key={key} n={n}{note}"


def try_claim(
    owner: str,
    *,
    takeover_note: str = "",
    now: float | None = None,
    red: MainRed | None = None,
    claim_dir: Path | None = None,
) -> tuple[bool, str]:
    """Return (True, message) when ``owner`` holds the lock, else (False, reason)."""
    ts = time.time() if now is None else now
    baseline = red if red is not None else _current_red()
    if not main_is_red(baseline):
        return False, f"{LINE_PREFIX} main is not red; nothing to claim"
    key = claim_key(baseline)
    labels = claim_labels(baseline)

    for remote in load_active_remote_claims(ts):
        ok_remote, remote_msg = check_remote_conflict(remote, owner, baseline, ts)
        if not ok_remote:
            return False, remote_msg

    github_sync: ClaimRecord | None = None
    with claim_lock(claim_dir):
        all_claims = load_file_claims(claim_dir)
        for live in (c for c in all_claims if not lease_expired(c, ts)):
            if claims_conflict(live, baseline) and live.owner != owner:
                overlap = claim_overlap(live, baseline)
                return (
                    False,
                    f"{LINE_PREFIX} held by {live.owner} since {live.claimed_at_unix:.0f}; "
                    f"overlapping failures ({len(overlap)})",
                )
        existing = primary_file_claim(all_claims, baseline, ts)
        if existing and not lease_expired(existing, ts):
            overlap = claim_overlap(existing, baseline)
            if overlap and existing.owner != owner:
                return (
                    False,
                    f"{LINE_PREFIX} held by {existing.owner} since {existing.claimed_at_unix:.0f}; "
                    f"overlapping failures ({len(overlap)})",
                )
            if existing.owner == owner and overlap:
                record = ClaimRecord(
                    main_sha=baseline.main_sha,
                    identities_key=key,
                    owner=owner,
                    claimed_at_unix=existing.claimed_at_unix,
                    identities=labels,
                )
                upsert_file_claim(record, claim_dir)
                github_sync = record
                msg = f"{LINE_PREFIX} already held by {owner} at main {baseline.main_sha[:8]} (refreshed baseline)"
            elif _matches_current(existing, baseline, ts):
                if existing.owner == owner:
                    return True, f"{LINE_PREFIX} already held by {owner} at main {baseline.main_sha[:8]}"
                return (
                    False,
                    f"{LINE_PREFIX} held by {existing.owner} since {existing.claimed_at_unix:.0f}; "
                    f"main {baseline.main_sha[:8]} identities_key={key}",
                )
            elif existing.main_sha == baseline.main_sha and existing.identities_key == key:
                return (
                    False,
                    f"{LINE_PREFIX} held by {existing.owner}; lease has not expired",
                )
            else:
                record = ClaimRecord(
                    main_sha=baseline.main_sha,
                    identities_key=key,
                    owner=owner,
                    claimed_at_unix=ts,
                    identities=labels,
                )
                upsert_file_claim(record, claim_dir)
                github_sync = record
                msg = _format_claimed_message(owner, baseline, key, takeover_note)
        elif existing and _matches_current(existing, baseline, ts):
            if existing.owner == owner:
                return True, f"{LINE_PREFIX} already held by {owner} at main {baseline.main_sha[:8]}"
            return (
                False,
                f"{LINE_PREFIX} held by {existing.owner} since {existing.claimed_at_unix:.0f}; "
                f"main {baseline.main_sha[:8]} identities_key={key}",
            )
        elif existing and existing.main_sha == baseline.main_sha and existing.identities_key == key:
            if not lease_expired(existing, ts):
                return (
                    False,
                    f"{LINE_PREFIX} held by {existing.owner}; lease has not expired",
                )
            if not takeover_note.strip():
                return (
                    False,
                    f"{LINE_PREFIX} lease expired but --takeover-note is required to take over from {existing.owner}",
                )
            record = ClaimRecord(
                main_sha=baseline.main_sha,
                identities_key=key,
                owner=owner,
                claimed_at_unix=ts,
                identities=labels,
            )
            upsert_file_claim(record, claim_dir)
            github_sync = record
            msg = _format_claimed_message(owner, baseline, key, takeover_note)
        else:
            record = ClaimRecord(
                main_sha=baseline.main_sha,
                identities_key=key,
                owner=owner,
                claimed_at_unix=ts,
                identities=labels,
            )
            upsert_file_claim(record, claim_dir)
            github_sync = record
            msg = _format_claimed_message(owner, baseline, key, takeover_note)
    if github_sync is not None:
        sync_github_claim(github_sync)
        ok_after, after_msg = reconcile_github_claim_after_sync(owner, baseline, claim_dir=claim_dir, ts=ts)
        if not ok_after:
            return False, after_msg
    return True, msg


def release(owner: str, *, claim_dir: Path | None = None) -> tuple[bool, str]:
    had_local = False
    local_other_owners: list[str] = []
    with claim_lock(claim_dir):
        for existing in load_file_claims(claim_dir):
            if existing.owner != owner:
                local_other_owners.append(existing.owner)
        had_local = remove_file_claims_for_owner(owner, claim_dir)

    mode = coord_mode()
    if mode in {"github", "both"}:
        issue = require_github_issue()
        remote_claims = load_github_active_claims(issue)
        now = time.time()
        remote = next(
            (record for _cid, record in remote_claims if record.owner == owner and not lease_expired(record, now)),
            None,
        )
        if remote is not None:
            sync_github_release(owner)
            if local_other_owners:
                others = ", ".join(sorted(set(local_other_owners)))
                return (
                    True,
                    f"{LINE_PREFIX} released remote claim for {owner}; local file held by {others} (unchanged)",
                )
            return True, f"{LINE_PREFIX} released by {owner}"

    if had_local:
        sync_github_release(owner)
        return True, f"{LINE_PREFIX} released by {owner}"
    if local_other_owners:
        others = ", ".join(sorted(set(local_other_owners)))
        return False, f"{LINE_PREFIX} held by {others}, not {owner}"
    return True, f"{LINE_PREFIX} no active claim"


def status(*, claim_dir: Path | None = None) -> str:
    red = _current_red()
    claims = load_file_claims(claim_dir)
    lines = [
        f"{LINE_PREFIX} main_sha={red.main_sha} identities={len(red.identities)} "
        f"identities_key={claim_key(red)} red={main_is_red(red)} "
        f"coord={coord_mode()}",
    ]
    if not claims:
        lines.append(f"{LINE_PREFIX} claim=none")
        return "\n".join(lines)
    now = time.time()
    for existing in claims:
        lines.append(
            f"{LINE_PREFIX} claim owner={existing.owner} main_sha={existing.main_sha} "
            f"identities_key={existing.identities_key} "
            f"age_s={now - existing.claimed_at_unix:.0f}"
        )
    return "\n".join(lines)
