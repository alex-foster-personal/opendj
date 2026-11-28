"""Eviction, status and clear for the peer USB cache."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .peer_usb import PeerUsbError
from .peer_usb_cache_state import (
    AUDIO_NAME,
    VUSB_CACHE_MAX_BYTES,
    _EVICT_LOCK,
    _LEASES,
    _LOCKS,
    _LOCKS_GUARD,
    _RESERVED,
    _RESERVE_GUARD,
    _size_or_zero,
    _under,
    require_real_root,
)

# ---------------------------------------------------------------- eviction and status


@dataclass(frozen=True)
class _Entry:
    path: Path
    size: int
    last_used: float
    has_audio: bool
    has_part: bool


def _entries(root: Path) -> list[_Entry]:
    """Every track entry (``<lender_id>/<stable_id>/``) with the bytes of all its files."""
    if not root.exists():
        return []
    out: list[_Entry] = []
    real_root = root.resolve()
    for found in root.glob("*/*"):
        # Never followed: a symlinked lender or entry dir is not cache, so it is never
        # measured or deleted (eviction would otherwise rmtree the link's target).
        if found.is_symlink() or found.parent.is_symlink():
            continue
        entry = real_root / found.parent.name / found.name
        try:
            stats = {p.name: p.stat() for p in entry.iterdir() if p.is_file()} if entry.is_dir() else {}
        except FileNotFoundError:
            continue  # evicted or renamed while this walk ran
        if stats:
            out.append(
                _Entry(
                    entry,
                    sum(st.st_size for st in stats.values()),
                    _last_served(stats),
                    AUDIO_NAME in stats,
                    f"{AUDIO_NAME}.part" in stats,
                )
            )
    return out


def _last_served(stats: dict[str, os.stat_result]) -> float:
    """Least recently SERVED orders eviction: the audio mtime (``mark_served`` touches it),
    so a row or anlz write never makes an unplayed track look recent. No audio: newest file."""
    return stats[AUDIO_NAME].st_mtime if AUDIO_NAME in stats else max(st.st_mtime for st in stats.values())


def _total_bytes(root: Path) -> int:
    """Every byte under the cache root, entries and per-lender files alike."""
    return sum(_size_or_zero(p) for p in root.rglob("*") if p.is_file()) if root.exists() else 0


def _download_in_flight(entry: Path) -> bool:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(entry)
    return lock is not None and lock.locked()


def evict(root: Path, max_bytes: int, *, keep: Path | None = None) -> list[Path]:
    """Delete least recently used track entries, whole, until every byte under ``root`` is
    within ``max_bytes``. ``keep`` (an entry dir) and entries mid-download are skipped."""
    require_real_root(root)
    with _EVICT_LOCK:
        return _evict_locked(root, max_bytes, keep=None if keep is None else keep.resolve())


def _evict_locked(root: Path, max_bytes: int, *, keep: Path | None) -> list[Path]:
    total = _total_bytes(root)
    evicted: list[Path] = []
    for entry in sorted(_entries(root), key=lambda e: e.last_used):
        if total <= max_bytes:
            break
        if entry.path == keep or entry.path in _LEASES or _download_in_flight(entry.path):
            continue
        if entry.path.exists():
            shutil.rmtree(entry.path)
            total -= entry.size
            evicted.append(entry.path)
    if total > max_bytes and root.exists():
        evicted += _evict_orphan_lenders(root, total - max_bytes, keep=keep)
    return evicted


def _orphan_lenders(root: Path) -> list[Path]:
    """Lender dirs holding no track entry; a symlink is never one (it is not cache)."""
    real_root = root.resolve()
    return [
        real_root / d.name for d in root.iterdir() if not d.is_symlink() and d.is_dir() and not _has_cached_entry(d)
    ]


def _has_cached_entry(lender: Path) -> bool:
    """Any entry dir holding a file (an empty one, left by a refused download, is not)."""
    return any(p.is_dir() and any(p.iterdir()) for p in lender.iterdir())


def _evict_orphan_lenders(root: Path, over: int, *, keep: Path | None) -> list[Path]:
    """Last resort: lender dirs holding no track entry (just a saved export), oldest first.
    A lender with cached tracks keeps its export: it is what loads them with the peer gone."""
    evicted: list[Path] = []
    for lender in sorted(
        _orphan_lenders(root), key=lambda d: max((p.stat().st_mtime for p in d.iterdir()), default=0.0)
    ):
        if over <= 0:
            break
        if keep is not None and keep.is_relative_to(lender):
            continue
        over -= sum(p.stat().st_size for p in lender.iterdir() if p.is_file())
        shutil.rmtree(lender)
        evicted.append(lender)
    return evicted


def status(root: Path, max_bytes: int = VUSB_CACHE_MAX_BYTES) -> dict[str, Any]:
    require_real_root(root)
    entries = _entries(root)
    return {
        "root": str(root),
        "entries": sum(1 for e in entries if e.has_audio),
        "bytes": _total_bytes(root),
        "max_bytes": max_bytes,
        "partial_downloads": sum(1 for e in entries if e.has_part),
    }


def clear(root: Path) -> int:
    """Delete the whole cache, or ``VUSB_DOWNLOAD_IN_PROGRESS`` while any transfer is in
    flight (removing its ``.part`` under it would fail that load, or the clear on Windows).
    Holds the admission guard, so no new download starts while it deletes."""
    require_real_root(root)
    with _RESERVE_GUARD:
        with _LOCKS_GUARD:
            busy = [entry.name for entry, lock in _LOCKS.items() if lock.locked() and _under(root, entry)]
        reserved = [entry for entry in _RESERVED if _under(root, entry)]
        if reserved or busy:
            in_flight = len(reserved) or len(busy)
            raise PeerUsbError(
                "VUSB_DOWNLOAD_IN_PROGRESS", f"{in_flight} peer download(s) in flight: clear the cache once they finish"
            )
        with _EVICT_LOCK:
            leased = [entry for entry in _LEASES if _under(root, entry)]
            if leased:
                raise PeerUsbError(
                    "VUSB_CACHE_IN_USE",
                    f"{len(leased)} cached track(s) are being served: clear the cache once they finish",
                )
            count = sum(1 for e in _entries(root) if e.has_audio)
            if root.exists():
                shutil.rmtree(root)
            return count
