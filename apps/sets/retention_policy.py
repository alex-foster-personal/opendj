"""Remembered audio retention policy and its prune plan (issue #10379).

Hour-long WAV sets fill a laptop at about 600 MB an hour. `retention.json` under the sets root
remembers `keep_days` and `max_total_gib`, both None (keep everything) by default, and `plan`
lists the audio segments the policy would remove: older than `keep_days`, then the oldest sessions'
audio until the total is no longer over `max_total_gib`. It only lists; nothing is deleted here.

Requirements (mini-PRD):
  / No file means keep everything.
    [if] a missing retention.json plans any removal [then] broken
  / A live or cloud-shared session is never planned, and neither is one whose manifest cannot be read.
    [if] a session with ended_at null or share_state shared_cloud is listed [then] broken
  / Only audio segments are listed.
    [if] timeline.jsonl or manifest.json is listed [then] broken
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from . import paths as sets_paths

RETENTION_FILE = "retention.json"
MANIFEST_FILE = "manifest.json"
GIB = 1024**3
SECONDS_PER_DAY = 86400.0


class RetentionPolicyError(ValueError):
    """retention.json is unreadable, or a limit is outside its domain."""


@dataclass(frozen=True)
class RetentionPolicy:
    keep_days: int | None = None
    max_total_gib: float | None = None

    def __post_init__(self) -> None:
        days = self.keep_days
        if days is not None and (isinstance(days, bool) or not isinstance(days, int) or days < 1):
            raise RetentionPolicyError(f"keep_days must be null or a whole number of days from 1, got {days!r}")
        gib = self.max_total_gib
        if gib is not None and (
            isinstance(gib, bool) or not isinstance(gib, int | float) or not math.isfinite(gib) or gib <= 0
        ):
            raise RetentionPolicyError(f"max_total_gib must be null or a finite number above 0, got {gib!r}")


def load(root: Path) -> RetentionPolicy:
    """The remembered policy; both limits None when no file exists. A corrupt file raises naming it."""
    path = Path(root) / RETENTION_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return RetentionPolicy()
    except json.JSONDecodeError as exc:
        raise RetentionPolicyError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict) or set(raw) - {"keep_days", "max_total_gib"}:
        raise RetentionPolicyError(f"{path} must be an object with only keep_days and max_total_gib")
    try:
        return RetentionPolicy(keep_days=raw.get("keep_days"), max_total_gib=raw.get("max_total_gib"))
    except RetentionPolicyError as exc:
        raise RetentionPolicyError(f"{path}: {exc}") from exc


def save(root: Path, policy: RetentionPolicy) -> RetentionPolicy:
    """Write the policy atomically under the sets root and return it."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{RETENTION_FILE}.", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(asdict(policy), indent=2, sort_keys=True) + "\n")
        os.replace(tmp, root / RETENTION_FILE)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return policy


@dataclass(frozen=True)
class _Session:
    started_at: str
    name: str
    segments: tuple[Path, ...]
    prunable: bool


def _sessions(root: Path) -> list[_Session]:
    out: list[_Session] = []
    for session_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        segments = tuple(sets_paths.segment_files(session_dir))
        try:
            manifest = json.loads((session_dir / MANIFEST_FILE).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            manifest = None
        if isinstance(manifest, dict):
            started = str(manifest.get("started_at") or "")
            prunable = manifest.get("ended_at") is not None and manifest.get("share_state") != "shared_cloud"
        else:
            started, prunable = "", False
        out.append(_Session(started_at=started, name=session_dir.name, segments=segments, prunable=prunable))
    out.sort(key=lambda s: (s.started_at, s.name))
    return out


def plan(root: Path, policy: RetentionPolicy, now: float) -> list[Path]:
    """The audio segments `policy` would remove at `now` (epoch seconds), oldest session first."""
    root = Path(root)
    if (policy.keep_days is None and policy.max_total_gib is None) or not root.is_dir():
        return []
    sessions = _sessions(root)
    listed: list[Path] = []
    if policy.keep_days is not None:
        cutoff = now - policy.keep_days * SECONDS_PER_DAY
        listed += [seg for s in sessions if s.prunable for seg in s.segments if seg.stat().st_mtime < cutoff]
    if policy.max_total_gib is not None:
        limit = policy.max_total_gib * GIB
        total = sum(seg.stat().st_size for s in sessions for seg in s.segments if seg not in listed)
        for session in sessions:
            if total <= limit:
                break
            if not session.prunable:
                continue
            for seg in session.segments:
                if seg not in listed:
                    listed.append(seg)
                    total -= seg.stat().st_size
    return listed
