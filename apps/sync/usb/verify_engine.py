"""Drive hashing, verification and remediation planning."""

from __future__ import annotations

import concurrent.futures as _cf
import time
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from apps.shared.hashing import HashCache, sha256_file
from apps.sync.usb import profile as profile_mod
from apps.sync.usb.diff import Op, Plan, compute_plan, enumerate_drive_files
from apps.sync.usb.layout import dst_relpath
from apps.sync.usb.marker import probe_volume_uuid
from apps.sync.usb.playlist_writer import PLAYLISTS_DIRNAME
from apps.sync.usb.state import CanonicalTrack, group_by_playlist
from apps.sync.usb.verify_types import (
    FileReport,
    FileStatus,
    VerifyReport,
    VolumeUuidLookup,
)


def _hash_parallel(
    paths: Iterable[Path],
    cache: HashCache | None,
    *,
    max_workers: int | None = None,
) -> dict[Path, str]:
    """Hash every file in ``paths`` (using the cache where possible)."""
    todo: list[Path] = []
    hits: dict[Path, str] = {}
    if cache is not None:
        for p in paths:
            cached = cache.get(p)
            if cached is not None:
                hits[p] = cached
            else:
                todo.append(p)
    else:
        todo = list(paths)

    if not todo:
        return hits

    import os as _os

    workers = max_workers if max_workers else min(8, (_os.cpu_count() or 2))

    def _work(p: Path) -> tuple[Path, str]:
        return p, sha256_file(p)

    # Workers return tuples; the pool writes to ``hits`` (main thread only,
    # via the _cf.map iterator) and the cache write is deferred until after
    # the pool has joined. HashCache wraps a sqlite3.Connection that is
    # bound to the thread that created it (check_same_thread defaults to
    # True); performing put() only on the main thread after the pool exits
    # makes the thread-safety contract explicit and defends against future
    # refactors that might move the call inside ``_work``.
    results: list[tuple[Path, str]] = []
    with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for path, digest in pool.map(_work, todo):
            hits[path] = digest
            results.append((path, digest))
    if cache is not None:
        for path, digest in results:
            try:
                cache.put(path, digest)
            except OSError:
                pass
    return hits


def _expected_paths(
    *,
    profile: profile_mod.Profile,
    canonical: list[CanonicalTrack],
) -> dict[PurePosixPath, CanonicalTrack]:
    """Compute the expected (dst_rel -> CanonicalTrack) map."""
    out: dict[PurePosixPath, CanonicalTrack] = {}
    grouped = group_by_playlist(canonical)
    for playlist_name, tracks in grouped.items():
        for idx, t in enumerate(tracks, start=1):
            rel = dst_relpath(
                layout=profile.layout,
                format_=profile.format,
                playlist=playlist_name,
                track_index=idx,
                artist=t.artist,
                album=t.album,
                title=t.title,
                src=t.source_path,
            )
            # First-wins on collision.
            if rel not in out:
                out[rel] = t
    return out


def _normalise_uuid(value: object) -> str | None:
    """``vol:``-free uppercase UUID text, or None for anything blank or not text."""
    if not isinstance(value, str):
        return None
    text = value.strip().removeprefix("vol:").strip().upper()
    return text or None


def _read_volume_uuid(lookup: VolumeUuidLookup, drive_root: Path) -> str | None:
    """The normalised UUID ``lookup`` reports for ``drive_root``; None when it fails (fail closed)."""
    try:
        return _normalise_uuid(lookup(drive_root))
    except (OSError, ValueError):
        return None


def verify_drive(
    *,
    profile: profile_mod.Profile,
    canonical: list[CanonicalTrack],
    drive_root: Path,
    hash_cache: HashCache | None = None,
    skip_playlists: bool = False,
    detect_renames: bool = True,
    max_workers: int | None = None,
    volume_uuid_lookup: VolumeUuidLookup | None = None,
) -> VerifyReport:
    """Build a :class:`VerifyReport` against the drive at ``drive_root``.

    The report is bound to the volume it verified: ``drive_uuid`` is the
    volume UUID read before and after hashing by ``volume_uuid_lookup``
    (default :func:`apps.sync.usb.marker.probe_volume_uuid`, ``diskutil`` on
    macOS). It is ``None`` when the UUID cannot be read or changed during the
    run (a stick swapped mid-verify), and an unbound report never passes
    :func:`require_successful_verification`.
    """
    t0 = time.monotonic()
    lookup = probe_volume_uuid if volume_uuid_lookup is None else volume_uuid_lookup
    uuid_before = _read_volume_uuid(lookup, drive_root)

    expected = _expected_paths(profile=profile, canonical=canonical)
    expected_hashes = {str(t.stable_id): t for t in canonical}
    expected_hash_to_track: dict[str, CanonicalTrack] = {}
    for t in canonical:
        # A content_hash is per-file; dupes are fine (first wins).
        expected_hash_to_track.setdefault(t.content_hash, t)

    drive_files = enumerate_drive_files(drive_root)
    drive_rels: dict[PurePosixPath, Path] = {
        PurePosixPath(p.relative_to(drive_root).as_posix()): p for p in drive_files
    }

    # Hash drive files (parallel) + expected sources (opt-out: we already
    # have content_hash from state.load).
    drive_hashes = _hash_parallel(drive_files, hash_cache, max_workers=max_workers)

    uuid_after = _read_volume_uuid(lookup, drive_root)
    report = VerifyReport(
        profile_name=profile.name,
        drive_root=drive_root,
        drive_uuid=uuid_before if uuid_before == uuid_after else None,
    )

    expected_rels = set(expected.keys())
    actual_rels = set(drive_rels.keys())

    # -- MISSING: expected but absent ---------------------------------------
    for rel in sorted(expected_rels - actual_rels, key=str):
        track = expected[rel]
        report.files.append(
            FileReport(
                status=FileStatus.MISSING,
                stable_id=track.stable_id,
                expected_path=str(rel),
                actual_path=None,
                expected_hash=track.content_hash,
                actual_hash=None,
                note="canonical expects, drive does not have",
            )
        )
        report.missing += 1

    # -- OK / CORRUPTED ------------------------------------------------------
    for rel in sorted(expected_rels & actual_rels, key=str):
        track = expected[rel]
        actual = drive_hashes.get(drive_rels[rel], "")
        if actual == track.content_hash:
            report.files.append(
                FileReport(
                    status=FileStatus.OK,
                    stable_id=track.stable_id,
                    expected_path=str(rel),
                    actual_path=str(rel),
                    expected_hash=track.content_hash,
                    actual_hash=actual,
                )
            )
            report.ok += 1
        else:
            report.files.append(
                FileReport(
                    status=FileStatus.CORRUPTED,
                    stable_id=track.stable_id,
                    expected_path=str(rel),
                    actual_path=str(rel),
                    expected_hash=track.content_hash,
                    actual_hash=actual,
                    note="hash differs from canonical",
                )
            )
            report.corrupted += 1

    # -- EXTRA / RENAMED -----------------------------------------------------
    extras = sorted(actual_rels - expected_rels, key=str)
    for rel in extras:
        actual_path = drive_rels[rel]
        actual_hash = drive_hashes.get(actual_path, "")
        if detect_renames and actual_hash in expected_hash_to_track:
            track = expected_hash_to_track[actual_hash]
            # Where does canonical think this track belongs?
            expected_rel: str | None = None
            for er, t in expected.items():
                if t.stable_id == track.stable_id:
                    expected_rel = str(er)
                    break
            report.files.append(
                FileReport(
                    status=FileStatus.RENAMED,
                    stable_id=track.stable_id,
                    expected_path=expected_rel,
                    actual_path=str(rel),
                    expected_hash=track.content_hash,
                    actual_hash=actual_hash,
                    note="bytes match canonical but path differs",
                )
            )
            report.renamed += 1
        else:
            report.files.append(
                FileReport(
                    status=FileStatus.EXTRA,
                    stable_id=None,
                    expected_path=None,
                    actual_path=str(rel),
                    expected_hash=None,
                    actual_hash=actual_hash,
                    note="not in profile",
                )
            )
            report.extra += 1

    # -- playlist sanity -----------------------------------------------------
    if not skip_playlists:
        pl_root = drive_root / PLAYLISTS_DIRNAME
        if pl_root.exists():
            for m3u8 in sorted(pl_root.glob("*.m3u8")):
                # Codex finding P10-F02: the pre-fix check only asserted
                # that entry lines *resolved*, so a truncated/corrupted
                # playlist (empty file, missing #EXTM3U header, or a
                # file with zero entry lines) silently passed as healthy.
                # We now require a valid header AND at least one resolved
                # entry; any unresolvable entry classifies the playlist
                # as broken.
                try:
                    text = m3u8.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    report.playlists_broken.append(m3u8.name)
                    continue
                lines = text.splitlines()
                # Find the first non-blank line; it must be the #EXTM3U
                # header per the playlist writer's output contract.
                header: str | None = None
                for ln in lines:
                    stripped = ln.strip()
                    if stripped:
                        header = stripped
                        break
                if header != "#EXTM3U":
                    report.playlists_broken.append(m3u8.name)
                    continue
                broken = False
                entry_count = 0
                drive_resolved = drive_root.resolve()
                for line in lines:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    # Resolve relative to the m3u8's dir.
                    try:
                        target = (m3u8.parent / line).resolve()
                    except OSError:
                        broken = True
                        break
                    try:
                        target.relative_to(drive_resolved)
                    except ValueError:
                        broken = True
                        break
                    if not target.exists():
                        broken = True
                        break
                    entry_count += 1
                if broken or entry_count == 0:
                    report.playlists_broken.append(m3u8.name)
                else:
                    report.playlists_ok += 1

    report.duration_seconds = round(time.monotonic() - t0, 3)
    return report


def plan_from_verify(
    *,
    profile: profile_mod.Profile,
    canonical: list[CanonicalTrack],
    report: VerifyReport,
    drive_root: Path,
    restrict_statuses: set[FileStatus] | None = None,
) -> Plan:
    """Build a remediation :class:`Plan` from ``report``.

    * MISSING   -> copy
    * CORRUPTED -> overwrite
    * EXTRA     -> delete
    * RENAMED   -> rename (uses ``Op.src = actual path on drive``)
    """
    # Start from an empty, canonical-backed plan so we can pick pieces out.
    base = compute_plan(profile=profile, canonical=canonical, drive_root=drive_root)
    expected_by_rel = {op.dst_rel: op for op in base.ops if op.kind in ("copy", "transcode", "overwrite")}

    # Build lookups.
    grouped = group_by_playlist(canonical)
    expected = _expected_paths(profile=profile, canonical=canonical)

    filtered: list[Op] = []
    for f in report.files:
        if restrict_statuses is not None and f.status not in restrict_statuses:
            continue
        if f.status is FileStatus.MISSING and f.expected_path:
            rel = PurePosixPath(f.expected_path)
            track = expected.get(rel)
            if track is None:
                continue
            kind = "transcode" if profile.needs_transcode else "copy"
            filtered.append(
                Op(
                    kind=kind,
                    dst=drive_root / rel,
                    dst_rel=rel,
                    src=track.source_path,
                    stable_id=track.stable_id,
                    expected_hash=track.content_hash,
                    reason="remediate: missing",
                    bytes_estimate=track.size_bytes,
                )
            )
        elif f.status is FileStatus.CORRUPTED and f.expected_path:
            rel = PurePosixPath(f.expected_path)
            track = expected.get(rel)
            if track is None:
                continue
            filtered.append(
                Op(
                    kind="overwrite",
                    dst=drive_root / rel,
                    dst_rel=rel,
                    src=track.source_path,
                    stable_id=track.stable_id,
                    expected_hash=track.content_hash,
                    reason="remediate: corrupted",
                    bytes_estimate=track.size_bytes,
                )
            )
        elif f.status is FileStatus.EXTRA and f.actual_path:
            rel = PurePosixPath(f.actual_path)
            filtered.append(
                Op(
                    kind="delete",
                    dst=drive_root / rel,
                    dst_rel=rel,
                    src=None,
                    stable_id=None,
                    expected_hash=None,
                    reason="remediate: extra",
                    bytes_estimate=0,
                )
            )
        elif f.status is FileStatus.RENAMED and f.expected_path and f.actual_path:
            rel_new = PurePosixPath(f.expected_path)
            rel_old = PurePosixPath(f.actual_path)
            track = expected.get(rel_new)
            if track is None:
                continue
            filtered.append(
                Op(
                    kind="rename",
                    dst=drive_root / rel_new,
                    dst_rel=rel_new,
                    src=drive_root / rel_old,
                    stable_id=track.stable_id,
                    expected_hash=track.content_hash,
                    reason="remediate: renamed",
                    bytes_estimate=0,
                )
            )

    total_bytes = sum(op.bytes_estimate for op in filtered if op.kind in ("copy", "transcode", "overwrite"))
    return Plan(
        profile_name=profile.name,
        drive_root=drive_root,
        ops=filtered,
        total_bytes=total_bytes,
        existing_bytes=base.existing_bytes,
        free_bytes_needed=int(total_bytes * 1.10),
        warnings=[],
        tracks_by_playlist=grouped,
    )


def report_to_jsonable(report: VerifyReport) -> dict:
    return {
        "profile_name": report.profile_name,
        "drive_root": str(report.drive_root),
        "drive_uuid": report.drive_uuid,
        "counts": {
            "ok": report.ok,
            "missing": report.missing,
            "extra": report.extra,
            "corrupted": report.corrupted,
            "renamed": report.renamed,
            "playlists_ok": report.playlists_ok,
            "playlists_broken": len(report.playlists_broken),
        },
        "duration_seconds": report.duration_seconds,
        "playlists_broken": report.playlists_broken,
        "files": [
            {
                "status": f.status.value,
                "stable_id": f.stable_id,
                "expected_path": f.expected_path,
                "actual_path": f.actual_path,
                "expected_hash": f.expected_hash,
                "actual_hash": f.actual_hash,
                "note": f.note,
            }
            for f in report.files
        ],
    }
