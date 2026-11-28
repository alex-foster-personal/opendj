"""Read-only USB export health for Pioneer deck classes (rules v0).

Table-driven pass/fail per deck class from filesystem, required export
artifacts, and path constraints. Never writes to the stick. Export apply
observation is process-local diagnostic state only: it is not persisted, has no
history, and is cleared when the daemon restarts.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from threading import Lock
from time import time
from typing import Literal

from apps.sync.usb.layout import path_segment_is_deck_safe

RULES_VERSION = "v0"

# Normalized filesystem tokens returned by :func:`detect_filesystem`.
FAT32_ALIASES = frozenset({"fat32", "msdos", "ms-dos", "fat", "vfat"})
EXFAT_ALIASES = frozenset({"exfat"})

PIONEER_EXPORT_PDB = PurePosixPath("PIONEER", "rekordbox", "export.pdb")
PIONEER_ONELIBRARY = PurePosixPath("PIONEER", "rekordbox", "exportLibrary.db")

# Conservative FAT32 path limit used by CDJ-2000-era readers (bytes, UTF-8).
FAT32_MAX_PATH_BYTES = 240

DECK_CLASS_IDS: tuple[str, ...] = (
    "cdj_nxs2",
    "cdj_3000",
    "cdj_3000x",
)


@dataclass(frozen=True, slots=True)
class DeckClassRule:
    deck_class: str
    label: str
    allowed_filesystems: frozenset[str]
    required_rel_paths: tuple[PurePosixPath, ...]
    max_path_bytes: int | None


V0_DECK_RULES: tuple[DeckClassRule, ...] = (
    DeckClassRule(
        deck_class="cdj_nxs2",
        label="CDJ-2000NXS2 class (Device Library, FAT32)",
        allowed_filesystems=frozenset({"fat32", "msdos"}),
        required_rel_paths=(PIONEER_EXPORT_PDB,),
        max_path_bytes=FAT32_MAX_PATH_BYTES,
    ),
    DeckClassRule(
        deck_class="cdj_3000",
        label="CDJ-3000 / XDJ-RX3 (Device Library)",
        allowed_filesystems=frozenset({"fat32", "msdos", "exfat"}),
        required_rel_paths=(PIONEER_EXPORT_PDB,),
        max_path_bytes=None,
    ),
    DeckClassRule(
        deck_class="cdj_3000x",
        label="CDJ-3000X / OPUS-QUAD / XDJ-AZ (Device Library Plus)",
        allowed_filesystems=frozenset({"fat32", "msdos", "exfat"}),
        required_rel_paths=(PIONEER_ONELIBRARY,),
        max_path_bytes=None,
    ),
)


@dataclass(frozen=True, slots=True)
class MountScan:
    mount_root: Path
    filesystem: str
    has_export_pdb: bool
    has_onelibrary: bool
    path_violations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DeckClassVerdict:
    deck_class: str
    label: str
    ok: bool
    failures: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VolumeExportHealth:
    volume_id: str
    rules_version: str
    filesystem: str
    scanned_paths: int
    deck_classes: tuple[DeckClassVerdict, ...]


def normalize_filesystem_token(raw: str) -> str:
    text = raw.strip().lower().replace("-", "").replace(" ", "")
    if text in FAT32_ALIASES or "fat32" in text or text == "fat":
        return "fat32"
    if text in EXFAT_ALIASES or text == "exfat":
        return "exfat"
    if text in {"msdos", "msdosfat"}:
        return "msdos"
    return text or "unknown"


def detect_filesystem(
    mount_root: Path,
    *,
    platform: str | None = None,
    diskutil_command: str | None = None,
    run_diskutil: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> str:
    """Return a normalized filesystem token for ``mount_root``, or ``unknown``."""
    current = sys.platform if platform is None else platform
    if current == "darwin":
        command = diskutil_command
        if command is None:
            from apps.shared.macos_diskutil import resolve_diskutil

            command = resolve_diskutil()
        if command is None:
            return "unknown"
        runner = run_diskutil
        if runner is None:
            runner = lambda args: subprocess.run(
                [command, *args],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        try:
            completed = runner(["info", "-plist", os.fspath(mount_root)])
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return "unknown"
        text = completed.stdout
        for key in ("FilesystemPersonality", "ContentType", "FileSystemPersonality"):
            match = re.search(rf"<key>{key}</key>\s*<string>([^<]+)</string>", text)
            if match:
                return normalize_filesystem_token(match.group(1))
        for line in text.splitlines():
            if "File System Personality:" in line or "Content (IOContent)" in line:
                _, _, tail = line.partition(":")
                if tail.strip():
                    return normalize_filesystem_token(tail)
    # Linux / Windows CI: best-effort from /proc/mounts when present.
    proc = Path("/proc/mounts")
    if proc.is_file():
        target = os.fspath(mount_root.resolve())
        for line in proc.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] == target:
                return normalize_filesystem_token(parts[2])
    return "unknown"


def _rel_from_root(root: Path, path: Path) -> PurePosixPath | None:
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None
    return PurePosixPath(*rel.parts)


def _path_byte_length(parts: tuple[str, ...]) -> int:
    return len("/".join(parts).encode("utf-8"))


def _segment_has_forbidden_chars(name: str) -> bool:
    return not path_segment_is_deck_safe(name)


def scan_mount_paths(
    mount_root: Path,
    *,
    max_entries: int = 5000,
) -> tuple[int, tuple[str, ...]]:
    """Walk ``mount_root`` read-only; return (file_count, violation messages)."""
    if not mount_root.is_dir():
        return 0, ("mount: not a directory",)
    violations: list[str] = []
    seen = 0
    root = mount_root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current = Path(dirpath)
        rel_dir = _rel_from_root(root, current)
        if rel_dir is None:
            dirnames.clear()
            continue
        for name in dirnames:
            if _segment_has_forbidden_chars(name):
                violations.append(f"path:{rel_dir / name}: forbidden characters")
        for name in filenames:
            seen += 1
            if seen > max_entries:
                violations.append("scan: stopped at entry limit")
                return seen, tuple(violations)
            rel = rel_dir / name
            if _segment_has_forbidden_chars(name):
                violations.append(f"path:{rel}: forbidden characters")
            if FAT32_MAX_PATH_BYTES is not None:
                if _path_byte_length(rel.parts) > FAT32_MAX_PATH_BYTES:
                    violations.append(f"path:{rel}: exceeds {FAT32_MAX_PATH_BYTES} bytes")
        if violations and len(violations) >= 20:
            break
    return seen, tuple(violations)


def scan_mount(
    mount_root: Path,
    *,
    filesystem: str | None = None,
    diskutil_command: str | None = None,
    run_diskutil: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> MountScan:
    root = mount_root.resolve()
    fs = (
        filesystem
        if filesystem is not None
        else detect_filesystem(
            root,
            diskutil_command=diskutil_command,
            run_diskutil=run_diskutil,
        )
    )
    has_pdb = (root / PIONEER_EXPORT_PDB).is_file()
    has_one = (root / PIONEER_ONELIBRARY).is_file()
    _, violations = scan_mount_paths(root)
    return MountScan(
        mount_root=root,
        filesystem=fs,
        has_export_pdb=has_pdb,
        has_onelibrary=has_one,
        path_violations=violations,
    )


def _path_requirement_met(root: Path, rel: PurePosixPath) -> bool:
    return (root / Path(*rel.parts)).is_file()


def evaluate_deck_class(rule: DeckClassRule, scan: MountScan) -> DeckClassVerdict:
    failures: list[str] = []
    if scan.filesystem not in rule.allowed_filesystems:
        failures.append(f"format:{scan.filesystem}")
    for rel in rule.required_rel_paths:
        if not _path_requirement_met(scan.mount_root, rel):
            failures.append(f"path:{rel.as_posix()}")
    if rule.max_path_bytes is not None:
        long_paths = [item for item in scan.path_violations if item.startswith("path:") and "exceeds" in item]
        failures.extend(long_paths)
    char_paths = [item for item in scan.path_violations if item.startswith("path:") and "forbidden" in item]
    failures.extend(char_paths)
    return DeckClassVerdict(
        deck_class=rule.deck_class,
        label=rule.label,
        ok=not failures,
        failures=tuple(failures),
    )


def evaluate_volume_health(
    *,
    volume_id: str,
    mount_root: Path,
    filesystem: str | None = None,
    diskutil_command: str | None = None,
    run_diskutil: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None,
) -> VolumeExportHealth:
    scan = scan_mount(
        mount_root,
        filesystem=filesystem,
        diskutil_command=diskutil_command,
        run_diskutil=run_diskutil,
    )
    count, _ = scan_mount_paths(scan.mount_root)
    classes = tuple(evaluate_deck_class(rule, scan) for rule in V0_DECK_RULES)
    return VolumeExportHealth(
        volume_id=volume_id,
        rules_version=RULES_VERSION,
        filesystem=scan.filesystem,
        scanned_paths=count,
        deck_classes=classes,
    )


ExportJobPhase = Literal["idle", "running", "succeeded", "failed"]

_RETRYABLE_USB_EXPORT_FAILURE_CODES = frozenset(
    {
        "usb_volume_busy",
        "template_changed",
        "target_changed",
        "target_identity_changed",
        "target_probe_failed",
        "promotion_failed",
    }
)


@dataclass(frozen=True, slots=True)
class ExportJobFailure:
    """Machine-readable failure details for one admitted export attempt."""

    code: str
    message: str
    retryable: bool
    terminal: bool

    def to_dict(self) -> dict[str, str | bool]:
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "terminal": self.terminal,
        }


@dataclass(frozen=True, slots=True)
class ExportJobResult:
    """The latest started apply attempt, with no durable job history."""

    job_id: str | None
    phase: ExportJobPhase
    failure: ExportJobFailure | None
    updated_at: float | None

    def to_dict(self) -> dict[str, object]:
        return {
            "job_id": self.job_id,
            "phase": self.phase,
            "failure": None if self.failure is None else self.failure.to_dict(),
            "updated_at": self.updated_at,
        }


def classify_usb_export_failure(code: str, message: str) -> ExportJobFailure:
    """Classify a failure without weakening any export safety check.

    A retryable result means recovery may be attempted after the cause is
    resolved. Changed templates or targets still require fresh planning and
    confirmation; it never means replaying a stale plan or ignoring identity,
    readback, or rollback checks. Unknown future codes fail closed as terminal.
    """
    retryable = code in _RETRYABLE_USB_EXPORT_FAILURE_CODES
    return ExportJobFailure(
        code=code,
        message=message,
        retryable=retryable,
        terminal=not retryable,
    )


@dataclass(slots=True)
class _ExportJobState:
    result: ExportJobResult = ExportJobResult(job_id=None, phase="idle", failure=None, updated_at=None)
    next_token: int = 0
    current_token: int | None = None


_EXPORT_JOB_LOCK = Lock()
_EXPORT_JOB_STATE = _ExportJobState()


def export_job_begin(job_id: str) -> int:
    """Mark the latest admitted apply attempt as running and return its token."""
    with _EXPORT_JOB_LOCK:
        _EXPORT_JOB_STATE.next_token += 1
        token = _EXPORT_JOB_STATE.next_token
        _EXPORT_JOB_STATE.current_token = token
        _EXPORT_JOB_STATE.result = ExportJobResult(
            job_id=job_id,
            phase="running",
            failure=None,
            updated_at=time(),
        )
        return token


def export_job_succeed(token: int) -> None:
    """Mark the current attempt succeeded; ignore stale completions."""
    with _EXPORT_JOB_LOCK:
        if token != _EXPORT_JOB_STATE.current_token:
            return
        _EXPORT_JOB_STATE.result = ExportJobResult(
            job_id=_EXPORT_JOB_STATE.result.job_id,
            phase="succeeded",
            failure=None,
            updated_at=time(),
        )


def export_job_fail(token: int, code: str, message: str) -> None:
    """Record a classified failure for the current attempt only."""
    with _EXPORT_JOB_LOCK:
        if token != _EXPORT_JOB_STATE.current_token:
            return
        _EXPORT_JOB_STATE.result = ExportJobResult(
            job_id=_EXPORT_JOB_STATE.result.job_id,
            phase="failed",
            failure=classify_usb_export_failure(code, message),
            updated_at=time(),
        )


def export_job_snapshot() -> ExportJobResult:
    """Return the immutable latest attempt snapshot."""
    with _EXPORT_JOB_LOCK:
        return _EXPORT_JOB_STATE.result


def export_job_reset_for_tests() -> None:
    """Reset process-local observation state for isolated tests."""
    with _EXPORT_JOB_LOCK:
        _EXPORT_JOB_STATE.next_token = 0
        _EXPORT_JOB_STATE.current_token = None
        _EXPORT_JOB_STATE.result = ExportJobResult(job_id=None, phase="idle", failure=None, updated_at=None)


__all__ = [
    "DECK_CLASS_IDS",
    "DeckClassVerdict",
    "ExportJobFailure",
    "ExportJobPhase",
    "ExportJobResult",
    "MountScan",
    "RULES_VERSION",
    "V0_DECK_RULES",
    "VolumeExportHealth",
    "detect_filesystem",
    "classify_usb_export_failure",
    "evaluate_deck_class",
    "evaluate_volume_health",
    "normalize_filesystem_token",
    "export_job_begin",
    "export_job_fail",
    "export_job_reset_for_tests",
    "export_job_snapshot",
    "export_job_succeed",
    "scan_mount",
    "scan_mount_paths",
]
