"""Shared constants, paths, locks and JSON sidecars for the peer USB cache."""

from __future__ import annotations

import json
import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .peer_usb import PeerUsbError, atomic_write_text, require_stable_id

#: Size cap for borrowed audio, in bytes (4 GiB: roughly 400 MP3s or 60 WAVs).
VUSB_CACHE_MAX_BYTES = 4 * 1024**3
CACHE_RELPATH = Path("state") / "peer-usb-cache"
#: Hard ceiling on one borrowed file when the lender names no size (a 2 h WAV is ~1.3 GB).
VUSB_FILE_MAX_BYTES = 2 * 1024**3
DOWNLOAD_TIMEOUT_S = httpx.Timeout(10.0, read=30.0)
#: Whole-transfer deadline: a lender dripping bytes cannot hold a worker forever.
DOWNLOAD_DEADLINE_S = 300.0
#: Headroom reserved with every download for the ``audio.meta.json`` written after it
#: (about 150 bytes), so the completed entry still fits the reservation it was admitted on.
META_RESERVE_BYTES = 512
#: How long a second request for the same track waits on a download in flight.
LOCK_WAIT_S = 5.0
AUDIO_NAME = "audio"

_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
#: Downloads in flight: their entry dir -> the per-file cap the audio may grow to. Held
#: until the audio and its sidecar are written and the cap enforced.
_RESERVED: dict[Path, int] = {}
_RESERVE_GUARD = threading.Lock()
#: One eviction or clear at a time: two passes picking the same victim would rmtree it twice.
_EVICT_LOCK = threading.RLock()
#: Entries a response is serving right now -> how many; eviction skips them, clear waits.
_LEASES: Counter[Path] = Counter()


@dataclass(frozen=True)
class CachedAudio:
    path: Path
    media_type: str
    size: int
    verified: bool


def cache_root(data_dir: Path) -> Path:
    return data_dir / CACHE_RELPATH


def require_real_root(root: Path) -> None:
    """A symlinked cache root is refused: containment checks on resolved paths would pass
    for whatever it points at, and eviction deletes ``*/*`` dirs under it."""
    if root.is_symlink():
        raise PeerUsbError("VUSB_CACHE_ROOT_SYMLINK", f"{root} is a symlink: the peer cache must be a real directory")


def _require_real_path_under(root: Path, path: Path) -> None:
    """``path`` lies lexically under ``root`` with no symlinked dir between them (a symlinked
    lender or entry dir would carry the write outside the cache)."""
    # Entry paths arrive resolved (``entry_dir``), the root as configured: match either form.
    base = root if path.is_relative_to(root) else root.resolve()
    if not path.is_relative_to(base):
        raise PeerUsbError("VUSB_CACHE_ROOT_SYMLINK", f"{path} is not under the peer cache {root}")
    step = base
    for part in path.relative_to(base).parts[:-1]:
        step = step / part
        if step.is_symlink():
            raise PeerUsbError(
                "VUSB_CACHE_ROOT_SYMLINK", f"{step} is a symlink inside the peer cache: refusing to write through it"
            )


def entry_dir(root: Path, lender_id: str, stable_id: str) -> Path:
    require_real_root(root)
    path = (root / lender_id / require_stable_id(stable_id)).resolve()
    if not path.is_relative_to(root.resolve()):
        raise PeerUsbError("VUSB_TRACK_ID_INVALID", f"{stable_id!r} escapes the cache")
    return path


@contextmanager
def _entry_lock(entry: Path) -> Iterator[None]:
    """One download per track: a prefetch and a deck load never fetch the same file twice.
    A second caller waits ``LOCK_WAIT_S`` then gets ``VUSB_DOWNLOAD_IN_PROGRESS`` (503),
    so a slow transfer never pins the engine's worker threads."""
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(entry, threading.Lock())
    if not lock.acquire(timeout=LOCK_WAIT_S):
        raise PeerUsbError("VUSB_DOWNLOAD_IN_PROGRESS", f"{entry.name} is still downloading from the peer")
    try:
        yield
    finally:
        lock.release()


# ---------------------------------------------------------------- json sidecars


def read_json(path: Path) -> dict[str, Any] | None:
    """The cached JSON document, or None when absent (including evicted mid-read: a miss)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    doc = json.loads(text)
    if not isinstance(doc, dict):
        raise PeerUsbError("VUSB_CACHE_CORRUPT", f"{path} is not a JSON object")
    return doc


def write_json(path: Path, doc: dict[str, Any]) -> None:
    atomic_write_text(path, json.dumps(doc, separators=(",", ":"), sort_keys=True))


def _under(root: Path, entry: Path) -> bool:
    """``entry`` (resolved, as ``entry_dir`` makes it) lies inside the cache ``root``."""
    return entry.is_relative_to(root.resolve())


def _size_or_zero(path: Path) -> int:
    """A file's size, 0 when it is absent or vanished mid-walk (an atomic write's temp file
    renamed, an entry evicted): the walk is a measurement, not a claim it still exists."""
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0
