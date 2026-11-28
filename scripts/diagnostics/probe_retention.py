"""Age retention for the probe's daily JSONL (issue #14919), stdlib-only like the rest of this package.

The probe caps each day but kept every day (778 MB, 69 files on silver). At each
rotation it now looks for ``opendj-performance-*.jsonl`` files last written more
than 14 days ago. By default that is a DRY RUN: one line names what it would move
and how many bytes. Only ``--retention-apply`` or ``MDT_AGE_RETENTION=apply`` acts,
and acting renames each file into the user's Trash (``~/.Trash`` on macOS), so it
can be put back. A file on another volume, or a platform with no Trash here, is
left where it is. Nothing but that one name pattern in the output dir is touched.

Runs under ``/usr/bin/python3`` 3.9: no 3.10+ runtime syntax.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

RETENTION_DAYS = 14
ENV_APPLY = "MDT_AGE_RETENTION"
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


def mac_trash_dir() -> Path | None:
    """The macOS user Trash, or None where this package knows no Trash."""

    return Path.home() / ".Trash" if sys.platform == "darwin" else None


def _move_into(trash: Path, path: Path) -> None:
    stem, suffix = path.stem, path.suffix
    for n in range(10_000):
        target = trash / (path.name if n == 0 else f"{stem} {n + 1}{suffix}")
        if not target.exists():
            os.rename(path, target)
            return
    raise FileExistsError(f"no free name for {path.name} in {trash}")


def prune_old_daily_jsonl(
    output_dir: Path,
    *,
    apply: bool | None = None,
    now: float | None = None,
    trash_dir: Callable[[], Path | None] | None = None,
    emit: Callable[[str], None] = print,
) -> list[Path]:
    """Dry-run or move to the Trash the daily JSONL older than 14 days; returns what was moved."""

    act = os.environ.get(ENV_APPLY, "").strip().lower() == "apply" if apply is None else apply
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
            f"[probe] age retention dry run ({ENV_APPLY}=apply or --retention-apply to act): "
            f"would move {len(expired)} file(s), {mib:.1f} MiB, to the Trash: {names}"
        )
        return []
    trash = (trash_dir or mac_trash_dir)()
    if trash is None or not trash.is_dir():
        emit(f"[probe] age retention kept {len(expired)} file(s): no Trash here, nothing removed")
        return []
    moved: list[Path] = []
    freed = 0
    for path, size in expired:
        try:
            _move_into(trash, path)
        except OSError as exc:
            emit(f"[probe] age retention kept {path.name}: {exc}")
            continue
        moved.append(path)
        freed += size
    emit(
        f"[probe] age retention moved {len(moved)} file(s) older than {RETENTION_DAYS} days "
        f"to the Trash, freed {freed / (1024 * 1024):.1f} MiB ({freed} bytes) once it is emptied"
    )
    return moved
