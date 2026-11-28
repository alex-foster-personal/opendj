"""Serial HTTP download and cache admission for the peer USB cache."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx

from apps.shared.hashing import sha256_audio_payload, sha256_file

from .peer_usb import PeerUsbError, normalize_hash
from .peer_usb_cache_evict import _total_bytes, evict
from .peer_usb_cache_state import (
    AUDIO_NAME,
    DOWNLOAD_DEADLINE_S,
    DOWNLOAD_TIMEOUT_S,
    META_RESERVE_BYTES,
    VUSB_CACHE_MAX_BYTES,
    VUSB_FILE_MAX_BYTES,
    CachedAudio,
    _EVICT_LOCK,
    _LEASES,
    _RESERVED,
    _RESERVE_GUARD,
    _entry_lock,
    _size_or_zero,
    _under,
    entry_dir,
    read_json,
    _require_real_path_under,
    require_real_root,
    write_json,
)

# ---------------------------------------------------------------- audio


def cached_audio(entry: Path) -> CachedAudio | None:
    """The entry's verified audio, or None when there is none. A pair that does not hold
    together (sidecar of the wrong shape, a non-audio type, a size that is not the file's)
    is not cached audio: the next download replaces it."""
    audio, meta = entry / AUDIO_NAME, read_json(entry / f"{AUDIO_NAME}.meta.json")
    if meta is None or not _meta_matches(audio, meta):
        return None
    return CachedAudio(audio, meta["media_type"], meta["size"], meta["verified"])


def _meta_matches(audio: Path, meta: dict[str, Any]) -> bool:
    media_type, size, verified = meta.get("media_type"), meta.get("size"), meta.get("verified")
    if not (isinstance(media_type, str) and media_type.startswith("audio/") and isinstance(verified, bool)):
        return False
    # A symlinked ``audio`` is never cached audio: it would serve whatever it points at.
    return (
        isinstance(size, int)
        and not isinstance(size, bool)
        and not audio.is_symlink()
        and _size_or_zero(audio) == size
        and audio.is_file()
    )


def lease(entry: Path) -> CachedAudio | None:
    """Pin an entry's cached audio for one response: eviction skips it and ``clear`` waits
    until ``release``. None when no audio is cached (never cached, or evicted just now)."""
    with _EVICT_LOCK:
        audio = cached_audio(entry)
        if audio is not None:
            _LEASES[entry.resolve()] += 1
        return audio


def release(entry: Path) -> None:
    """End one ``lease``."""
    key = entry.resolve()
    with _EVICT_LOCK:
        if _LEASES[key] <= 0:
            raise RuntimeError(f"release of {key} without a lease")
        _LEASES[key] -= 1
        if _LEASES[key] == 0:
            del _LEASES[key]


def mark_served(audio: CachedAudio) -> None:
    """Least-recently-served order for eviction is the audio file's mtime."""
    os.utime(audio.path)


#: The served audio type -> the file suffix the tag-free payload hash keys its format on
#: (the download itself is named ``audio.part``, which names no format).
SUFFIX_FOR_MEDIA_TYPE: dict[str, str] = {
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/aiff": ".aiff",
    "audio/x-aiff": ".aiff",
    "audio/flac": ".flac",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
}


def _verify(path: Path, whole_hex: str, expected: list[str], media_type: str) -> bool:
    """True when the bytes match any hash the lender named (whole file or tag-free
    payload, read in the format ``media_type`` names); False when the lender named none.
    A mismatch raises."""
    wanted = {normalize_hash(h) for h in expected}
    if not wanted:
        return False
    if whole_hex in wanted:
        return True
    if normalize_hash(sha256_audio_payload(path, suffix=SUFFIX_FOR_MEDIA_TYPE.get(media_type))) in wanted:
        return True
    raise PeerUsbError("VUSB_HASH_MISMATCH", f"downloaded bytes match none of the lender's hashes {sorted(wanted)}")


def served_media_type(header: str) -> str:
    """The bare media type when it is ``audio/*``, else opaque bytes. Downloads refuse a
    non-audio answer outright (``VUSB_NOT_AUDIO``); this is the second fence for any file
    served from this engine's origin (a text/html would otherwise run as a page here)."""
    media_type = header.split(";", maxsplit=1)[0].strip().lower()
    return media_type if media_type.startswith("audio/") else "application/octet-stream"


def _check_progress(written: int, max_bytes: int, deadline: float) -> None:
    if written > max_bytes:
        raise PeerUsbError("VUSB_FILE_TOO_LARGE", f"the peer sent more than the {max_bytes} byte cap")
    if time.monotonic() > deadline:
        raise PeerUsbError("VUSB_PEER_UNREACHABLE", f"the download outlived {DOWNLOAD_DEADLINE_S:.0f} s")


def _copy_capped(
    response: httpx.Response, part: Path, mode: str, written: int, max_bytes: int, deadline: float
) -> None:
    # No chunk_size: each network read is yielded as it lands, so a peer dripping a few
    # bytes under the read timeout still meets the whole-transfer deadline on every read.
    with part.open(mode) as out:
        for chunk in response.iter_bytes():
            written += len(chunk)
            _check_progress(written, max_bytes, deadline)
            out.write(chunk)


def _write_mode(response: httpx.Response, offset: int) -> str:
    """``ab`` for a resume the peer honored, ``wb`` for a whole file, else the typed refusal."""
    if (
        response.status_code == 206
        and offset
        and response.headers.get("content-range", "").startswith(f"bytes {offset}-")
    ):
        return "ab"
    if response.status_code == 200:
        return "wb"
    if response.status_code in (401, 403):
        raise PeerUsbError("peer_refused", f"the peer refused the audio ({response.status_code})")
    if response.status_code == 404:
        # The body is never read: a hostile 404 could be unbounded or drip forever.
        raise PeerUsbError("VUSB_NOT_SHARED", "the peer does not lend this track (404)")
    raise PeerUsbError("VUSB_PEER_ERROR", f"the peer answered {response.status_code} for audio")


def _download(url: str, headers: dict[str, str], part: Path, max_bytes: int) -> str:
    """Fill ``part`` from ``url``, resuming from its current size, never past ``max_bytes``
    nor ``DOWNLOAD_DEADLINE_S``. Returns the media type to serve. A resume the lender
    answers 416 (the kept ``.part`` is at or past its current file: a crash after the last
    byte, or a file that shrank since) can never succeed, so the ``.part`` is dropped and
    the whole file is fetched once more, instead of refusing that track forever."""
    media_type = _download_once(url, headers, part, max_bytes)
    if media_type is None:
        media_type = _download_once(url, headers, part, max_bytes)
    if media_type is None:
        raise RuntimeError(f"a whole-file request for {url} was answered as a refused resume")
    return media_type


def _download_once(url: str, headers: dict[str, str], part: Path, max_bytes: int) -> str | None:
    """One request; None when a resume was refused with 416 and ``part`` was dropped."""
    offset = part.stat().st_size if part.exists() else 0
    deadline = time.monotonic() + DOWNLOAD_DEADLINE_S
    request_headers = {**headers, **({"Range": f"bytes={offset}-"} if offset else {})}
    with httpx.stream("GET", url, headers=request_headers, timeout=DOWNLOAD_TIMEOUT_S) as response:
        if response.status_code == 416 and offset:
            part.unlink(missing_ok=True)
            return None
        mode = _write_mode(response, offset)
        media_type = served_media_type(response.headers.get("content-type", ""))
        if not media_type.startswith("audio/"):
            raise PeerUsbError(
                "VUSB_NOT_AUDIO", f"the peer answered {response.headers.get('content-type')!r} for audio"
            )
        written = offset if mode == "ab" else 0
        announced = response.headers.get("content-length")
        if announced is not None and announced.isdigit() and written + int(announced) > max_bytes:
            raise PeerUsbError(
                "VUSB_FILE_TOO_LARGE", f"the peer offers {written + int(announced)} bytes, over the {max_bytes} cap"
            )
        try:
            _copy_capped(response, part, mode, written, max_bytes, deadline)
        except PeerUsbError as exc:
            if exc.code == "VUSB_FILE_TOO_LARGE":
                part.unlink(missing_ok=True)
            raise
        except OSError as exc:
            part.unlink(missing_ok=True)
            raise PeerUsbError("VUSB_CACHE_WRITE_FAILED", f"writing {part} failed: {exc}") from exc
    return media_type


def ensure_audio(
    root: Path,
    lender_id: str,
    stable_id: str,
    *,
    peer: Callable[[], tuple[str, dict[str, str]]],
    hashes: list[str],
    size_bytes: int | None,
    max_bytes: int = VUSB_CACHE_MAX_BYTES,
) -> CachedAudio:
    """The cached audio, downloading it first when absent. ``peer`` (url, headers) is only
    called on a miss, so a cached track never needs the peer or its config. Peer failures raise ``VUSB_PEER_UNREACHABLE``."""
    entry = entry_dir(root, lender_id, stable_id)
    hit = cached_audio(entry)
    if hit is not None:
        return hit  # a deck load of a cached track does no cache walk
    try:
        return _ensure_audio_locked(root, entry, peer=peer, hashes=hashes, size_bytes=size_bytes, max_bytes=max_bytes)
    finally:
        # Unlocked now, whether the download worked or not (a failed one keeps its .part):
        # entries that concurrent downloads skipped while locked are evictable.
        evict(root, max_bytes, keep=entry)


def _ensure_audio_locked(
    root: Path,
    entry: Path,
    *,
    peer: Callable[[], tuple[str, dict[str, str]]],
    hashes: list[str],
    size_bytes: int | None,
    max_bytes: int,
) -> CachedAudio:
    with _entry_lock(entry):
        hit = cached_audio(entry)
        if hit is not None:
            return hit
        part = entry / f"{AUDIO_NAME}.part"
        # No valid pair here (checked above): a leftover audio or sidecar from a crash is
        # dropped, so it neither lingers outside the reservation nor reads as cached.
        (entry / AUDIO_NAME).unlink(missing_ok=True)
        (entry / f"{AUDIO_NAME}.meta.json").unlink(missing_ok=True)
        if not hashes:
            # Nothing can verify a resume: a lender file changed between attempts would be
            # spliced (old prefix, new tail) and cached. Without hashes, start over.
            part.unlink(missing_ok=True)
        # A file bigger than the whole cache (less its sidecar's headroom) can never be kept
        # under the cap: it is refused as too large.
        file_cap = min(
            size_bytes if size_bytes is not None else VUSB_FILE_MAX_BYTES,
            VUSB_FILE_MAX_BYTES,
            max_bytes - META_RESERVE_BYTES,
        )
        # The reservation is held until the audio AND its sidecar are written and the cap
        # enforced, so no download admitted meanwhile can take the sidecar's headroom.
        with _admitted(root, entry, file_cap, max_bytes):
            try:
                url, headers = peer()
                media_type = _download(url, headers, part, file_cap)
            except httpx.HTTPError as exc:
                raise PeerUsbError(
                    "VUSB_PEER_UNREACHABLE", f"the peer went away mid-download: {type(exc).__name__}: {exc}"
                ) from exc
            digest = normalize_hash(sha256_file(part))
            try:
                verified = _verify(part, digest, hashes, media_type)
            except PeerUsbError:
                part.unlink(missing_ok=True)
                raise
            size = part.stat().st_size
            _finalize(entry, part, {"media_type": media_type, "size": size, "sha256": digest, "verified": verified})
            audio = cached_audio(entry)
            if audio is None:
                raise RuntimeError(f"{entry} lost its audio right after writing it")
            evict(root, max_bytes, keep=entry)
            return audio


def _finalize(entry: Path, part: Path, meta: dict[str, Any]) -> None:
    """Promote a verified partial to the cached audio and write its sidecar. A disk that
    fills here is ``VUSB_CACHE_WRITE_FAILED`` (507) with nothing half-cached left behind."""
    try:
        os.replace(part, entry / AUDIO_NAME)
        write_json(entry / f"{AUDIO_NAME}.meta.json", meta)
    except OSError as exc:
        for leftover in (part, entry / AUDIO_NAME, entry / f"{AUDIO_NAME}.meta.json"):
            if leftover.is_file() or leftover.is_symlink():
                leftover.unlink()
        raise PeerUsbError(
            "VUSB_CACHE_WRITE_FAILED", f"finishing {entry.name} in the peer cache failed: {exc}"
        ) from exc


@contextmanager
def _admitted(root: Path, entry: Path, file_cap: int, max_bytes: int) -> Iterator[None]:
    """Reserve the bytes this download may still write before it starts, so concurrent
    downloads together stay under ``max_bytes``. Room is made by eviction first; when the
    cache still cannot hold every reservation, ``VUSB_CACHE_FULL`` (nothing is fetched)."""
    with _RESERVE_GUARD:
        others = _reserved_remaining(root, exclude=entry)
        need = max(file_cap + META_RESERVE_BYTES - _download_bytes(entry), 0)
        evict(root, max_bytes - others - need, keep=entry)
        total = _total_bytes(root)
        if total + others + need > max_bytes:
            raise PeerUsbError(
                "VUSB_CACHE_FULL",
                f"the peer cache cannot hold {need} more bytes: {total} cached, {others} reserved by downloads in flight, cap {max_bytes}",
            )
        _RESERVED[entry] = file_cap
        # Created under the guard: ``clear`` holds it too, so it never removes this dir
        # between admission and the first write.
        entry.mkdir(parents=True, exist_ok=True)
    try:
        yield
    finally:
        with _RESERVE_GUARD:
            _RESERVED.pop(entry, None)


def _reserved_remaining(root: Path, *, exclude: Path | None) -> int:
    """Bytes downloads in flight UNDER ``root`` may still write (call with ``_RESERVE_GUARD``
    held). Scoped per root: the booth cache and the borrowed-USB cache are separate caches
    with separate caps, so one's transfers never count against the other's room."""
    return sum(
        max(cap + META_RESERVE_BYTES - _download_bytes(other), 0)
        for other, cap in _RESERVED.items()
        if other != exclude and _under(root, other)
    )


def _download_bytes(entry: Path) -> int:
    """Bytes a download has already put in its entry: the partial, or the audio and sidecar."""
    return sum(_size_or_zero(entry / name) for name in (f"{AUDIO_NAME}.part", AUDIO_NAME, f"{AUDIO_NAME}.meta.json"))


def write_json_capped(root: Path, path: Path, doc: dict[str, Any], max_bytes: int = VUSB_CACHE_MAX_BYTES) -> None:
    """``write_json`` for a file under ``root``, then hold the cache to its cap (never
    evicting the entry just written). When the cap cannot be met without that entry, the
    file just written is removed again and ``VUSB_CACHE_FULL`` raised: no entry outgrows it."""
    require_real_root(root)  # before the write: never through a symlinked root
    _require_real_path_under(root, path)
    # Under the admission guard, counting what downloads in flight have reserved: a write
    # must never take bytes a transfer was admitted on, nor interleave with a clear.
    # And under the eviction lock: no pass can remove this entry mid-write.
    with _RESERVE_GUARD, _EVICT_LOCK:
        write_json(path, doc)
        reserved = _reserved_remaining(root, exclude=None)
        evict(root, max_bytes - reserved, keep=path.parent)
        total = _total_bytes(root)
        if total + reserved > max_bytes:
            path.unlink(missing_ok=True)
            raise PeerUsbError(
                "VUSB_CACHE_FULL",
                f"{path.name} does not fit the {max_bytes} byte peer cache ({total} bytes after eviction, {reserved} reserved by downloads)",
            )
