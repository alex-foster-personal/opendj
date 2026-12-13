"""Age retention for the probe's daily JSONL (issue #14919), stdlib-only like the rest of this package.

The probe caps each day but kept every day (778 MB, 69 files on silver). At each
rotation it now looks for ``opendj-performance-*.jsonl`` files last written more
than 14 days ago and DELETES them (they are regenerable logs; the Trash would keep
the bytes on disk). That is the default (PLATFORM-17287). ``MDT_AGE_RETENTION=dry-run``
(or ``off``) opts out: one line then names what it would delete and how many bytes.
Nothing but that one name pattern in the output dir is touched.

Runs under ``/usr/bin/python3`` 3.9: no 3.10+ runtime syntax.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

RETENTION_DAYS = 14
ENV_APPLY = "MDT_AGE_RETENTION"
OPT_OUT_VALUES = frozenset({"dry-run", "dryrun", "off", "0", "false", "no"})
DAILY_GLOB = "opendj-performance-*.jsonl"


def expired_daily_files(output_dir: Path, now: float, max_age_days: float = RETENTION_DAYS) -> list[tuple[Path, int]]:
    """The probe's daily JSONL files last written before the cutoff, with their sizes."""

    cutoff = now - max_age_days * 86400
    found: list[tuple[Path, int]] = []
    for path in sorted(output_dir.glob(DAILY_GLOB)):
        if path.is_symlink() or not path.is_file():
            continue
        st = path.stat()
        if st.st_mtime < cutoff:
            found.append((path, st.st_size))
    return found


def prune_old_daily_jsonl(
    output_dir: Path,
    *,
    apply: bool | None = None,
    now: float | None = None,
    emit: Callable[[str], None] = print,
) -> list[Path]:
    """Delete (or, opted out, only report) the daily JSONL older than 14 days; returns what was deleted."""

    act = os.environ.get(ENV_APPLY, "").strip().lower() not in OPT_OUT_VALUES if apply is None else apply
    try:
        expired = expired_daily_files(output_dir, time.time() if now is None else now)
    except OSError as exc:
        emit(f"[probe] age retention skipped: {exc}")
        return []
    if not expired:
        return []
    mib = sum(size for _, size in expired) / (1024 * 1024)
    names = ", ".join(path.name for path, _ in expired)
    if not act:
        emit(
            f"[probe] age retention dry run ({ENV_APPLY} is set to opt out): "
            f"would delete {len(expired)} file(s), {mib:.1f} MiB: {names}"
        )
        return []
    deleted: list[Path] = []
    freed = 0
    for path, size in expired:
        try:
            path.unlink()
        except OSError as exc:
            emit(f"[probe] age retention kept {path.name}: {exc}")
            continue
        deleted.append(path)
        freed += size
    emit(
        f"[probe] age retention deleted {len(deleted)} file(s) older than {RETENTION_DAYS} days, "
        f"freed {freed / (1024 * 1024):.1f} MiB ({freed} bytes)"
    )
    return deleted
