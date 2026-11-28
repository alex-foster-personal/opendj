"""Execute a stick import plan with verified atomic copies and no stick writes.

Only ``copy`` items write, to unique temporary files beside their destinations.
Size, SHA-256 and source metadata must agree before replacement. Failures retain
both paths and do not stop independent items; progress callbacks run once per item.
Resolved containment is checked before writes and again before publication. This
is not an adversarial race-proof filesystem sandbox. Source reads can change atime.
"""

import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from apps.shared.hashing import sha256_file
from apps.sync.usb.stick_import_plan import StickImportItem, StickImportPlan

CopyStatus = Literal["copied", "skipped", "failed"]


@dataclass(frozen=True)
class CopyFailure:
    source: Path
    destination: Path
    reason: str


@dataclass(frozen=True)
class CopyReport:
    copied: int
    skipped: int
    failed: tuple[CopyFailure, ...]


@dataclass(frozen=True)
class CopyProgress:
    item: StickImportItem
    completed: int
    total: int
    status: CopyStatus
    reason: str | None


def same_file(source: Path, destination: Path) -> bool:
    """Read-only presence policy: regular files of equal size and SHA-256 match.

    Missing/non-file destinations are absent; other stat/read failures propagate.
    """
    source_stat = source.stat()
    if not stat.S_ISREG(source_stat.st_mode):
        raise ValueError(f"source is not a regular file: {source}")
    try:
        destination_stat = destination.stat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(destination_stat.st_mode) or source_stat.st_size != destination_stat.st_size:
        return False
    return sha256_file(source) == sha256_file(destination)


def copy_plan(
    plan: StickImportPlan,
    *,
    mount: Path,
    on_progress: Callable[[CopyProgress], None],
) -> CopyReport:
    """Copy in plan order, isolating file failures but propagating callback failures."""
    resolved_mount = _resolve_path(mount)
    copied = skipped = 0
    failures: list[CopyFailure] = []
    for completed, item in enumerate(plan.items, start=1):
        reason = None
        try:
            status: CopyStatus = _execute_item(item, resolved_mount)
        except (OSError, ValueError) as exc:
            reason = f"{type(exc).__name__}: {exc}"
            failures.append(CopyFailure(item.source, item.destination, reason))
            status = "failed"
        if status == "copied":
            copied += 1
        elif status == "skipped":
            skipped += 1
        on_progress(CopyProgress(item, completed, len(plan.items), status, reason))
    return CopyReport(copied, skipped, tuple(failures))


def _execute_item(item: StickImportItem, mount: Path) -> Literal["copied", "skipped"]:
    if item.action == "copy":
        _copy_verified(item, mount)
        status: Literal["copied", "skipped"] = "copied"
    elif item.action in {"skip_present", "reference"}:
        status = "skipped"
    else:
        raise ValueError(f"unsupported import action: {item.action!r}")
    return status


def _resolve_path(path: Path) -> Path:
    """Normalize Python 3.11 symlink-loop errors at the filesystem boundary."""
    try:
        return path.resolve()
    except RuntimeError as exc:
        raise ValueError(f"cannot resolve {path}: {type(exc).__name__}: {exc}") from exc


def _destination_outside_mount(destination: Path, mount: Path) -> Path:
    resolved = _resolve_path(destination)
    if resolved.is_relative_to(mount):
        raise ValueError(f"destination resolves under mount: {destination}")
    return resolved


def _source_fingerprint(source: Path) -> tuple[int, int, int, int, int]:
    metadata = source.stat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(f"source is not a regular file: {source}")
    return (metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)


def _require_unchanged_destination(item: StickImportItem, destination: Path, mount: Path) -> None:
    if (
        _destination_outside_mount(item.destination, mount) != destination
        or _resolve_path(destination.parent) != destination.parent
    ):
        raise ValueError(f"destination resolution changed during copy: {item.destination}")


def _verify_copy(source: Path, temporary: Path, fingerprint: tuple[int, int, int, int, int], source_hash: str) -> None:
    if temporary.stat().st_size != fingerprint[2]:
        raise ValueError(f"copied size does not match source: {source}")
    if sha256_file(temporary) != source_hash:
        raise ValueError(f"copied SHA-256 does not match source: {source}")
    if _source_fingerprint(source) != fingerprint:
        raise ValueError(f"source changed during copy: {source}")


def _copy_verified(item: StickImportItem, mount: Path) -> None:
    source = _resolve_path(item.source)
    destination = _destination_outside_mount(item.destination, mount)
    if not source.is_relative_to(mount):
        raise ValueError(f"source resolves outside mount: {item.source}")
    fingerprint = _source_fingerprint(source)
    source_hash = sha256_file(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    _require_unchanged_destination(item, destination, mount)
    temporary: Path | None = None
    failure: OSError | ValueError | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".part",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            with source.open("rb") as input_file:
                shutil.copyfileobj(input_file, output)
            output.flush()
            os.fsync(output.fileno())
        _verify_copy(source, temporary, fingerprint, source_hash)
        _require_unchanged_destination(item, destination, mount)
        os.replace(temporary, destination)
        temporary = None
    except (OSError, ValueError) as exc:
        failure = exc
        raise
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError as cleanup_error:
                detail = f"{type(failure).__name__}: {failure}; " if failure is not None else ""
                raise OSError(
                    f"{detail}temporary cleanup failed for {temporary}: {type(cleanup_error).__name__}: {cleanup_error}"
                ) from cleanup_error
