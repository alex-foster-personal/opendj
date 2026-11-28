"""Host-local claim file persistence and locking."""

from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

from apps.shared import file_lock

from scripts.ci_main_red import MainRed

from scripts.ci_main_red_repair_claim_config import (
    ClaimRecord,
    claim_key,
    claim_slot_key,
    claims_conflict,
    lease_expired,
    record_from_payload,
    record_to_payload,
    resolve_claim_dir,
)


def claim_file_paths(claim_dir: Path | None = None) -> tuple[Path, Path]:
    base = resolve_claim_dir(claim_dir)
    return base / "main-red-repair-claim.json", base / "main-red-repair-claim.lock"


@contextlib.contextmanager
def claim_lock(claim_dir: Path | None = None):
    _, lock_path = claim_file_paths(claim_dir)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
    file_lock.lock_exclusive(fd)
    try:
        yield
    finally:
        file_lock.unlock(fd)
        os.close(fd)


_FILE_CLAIMS_VERSION = 2


def load_file_claims(claim_dir: Path | None = None) -> list[ClaimRecord]:
    claim_file, _ = claim_file_paths(claim_dir)
    if not claim_file.is_file():
        return []
    raw = json.loads(claim_file.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and raw.get("version") == _FILE_CLAIMS_VERSION:
        claims_raw = raw.get("claims")
        if not isinstance(claims_raw, list):
            raise ValueError(f"corrupt claim file: {claim_file}")
        return [record_from_payload(item) for item in claims_raw]
    if isinstance(raw, dict) and "owner" in raw:
        return [record_from_payload(raw)]
    raise ValueError(f"corrupt claim file: {claim_file}")


def save_file_claims(claims: list[ClaimRecord], claim_dir: Path | None = None) -> None:
    claim_file, _ = claim_file_paths(claim_dir)
    if not claims:
        claim_file.unlink(missing_ok=True)
        return
    payload = {
        "version": _FILE_CLAIMS_VERSION,
        "claims": [record_to_payload(record) for record in claims],
    }
    tmp = claim_file.with_suffix(f".tmp.{time.time_ns()}")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(claim_file)


def upsert_file_claim(record: ClaimRecord, claim_dir: Path | None = None) -> None:
    """Persist ``record`` for its owner/failure slot while preserving all other claims."""
    slot = claim_slot_key(record)
    kept = [c for c in load_file_claims(claim_dir) if claim_slot_key(c) != slot]
    kept.append(record)
    save_file_claims(kept, claim_dir)


def remove_file_claims_for_owner(owner: str, claim_dir: Path | None = None) -> bool:
    claims = load_file_claims(claim_dir)
    remaining = [c for c in claims if c.owner != owner]
    had = len(remaining) < len(claims)
    save_file_claims(remaining, claim_dir)
    return had


def clear_file(claim_dir: Path | None = None) -> None:
    claim_file, _ = claim_file_paths(claim_dir)
    claim_file.unlink(missing_ok=True)


def primary_file_claim(claims: list[ClaimRecord], baseline: MainRed, ts: float) -> ClaimRecord | None:
    if not claims:
        return None
    key = claim_key(baseline)
    live = [c for c in claims if not lease_expired(c, ts)]
    for record in live:
        if claims_conflict(record, baseline):
            return record
    for record in live:
        if record.identities_key == key:
            return record
    if live:
        return None
    for record in claims:
        if record.identities_key == key or claims_conflict(record, baseline):
            return record
    return claims[0]
