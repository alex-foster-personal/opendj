"""Parallel ranged download for the peer USB cache (booth transfer)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

from apps.shared.hashing import sha256_file

from .peer_usb import PeerUsbError, normalize_hash
from .peer_usb_cache_download import (
    _admitted,
    _finalize,
    _verify,
    cached_audio,
    served_media_type,
)
from .peer_usb_cache_evict import evict
from .peer_usb_cache_state import (
    AUDIO_NAME,
    DOWNLOAD_DEADLINE_S,
    VUSB_FILE_MAX_BYTES,
    CachedAudio,
    _entry_lock,
    entry_dir,
    read_json,
    write_json,
)

# ---------------------------------------------------------------- parallel ranged download (B2BBOOTH-40..43)

#: Per-range progress of a parallel download, beside its ``audio.part`` (resume state).
RANGES_NAME = f"{AUDIO_NAME}.ranges.json"
#: How often the range sidecar is rewritten while bytes arrive (a crash loses at most this much).
RANGES_SAVE_S = 1.0
#: Per-request timeouts of one range stream; a stalled stream is reopened from its last byte.
RANGE_TIMEOUT_S = httpx.Timeout(5.0, read=5.0)


class RangeWindow(Protocol):
    """Bounds bytes requested-but-not-received across range streams (the booth's pacer)."""

    def chunk_bytes(self, streams: int) -> int: ...
    def acquire(self, nbytes: int, cancel: threading.Event | None = None) -> None: ...
    def release(self, nbytes: int) -> None: ...


@dataclass(frozen=True)
class FetchControl:
    """How a parallel ranged download runs: its streams, deadline, window, progress and cancel.
    With no window each range is one request for all its bytes; with one, each request asks
    for ``window.chunk_bytes(streams)`` bytes and only once the window grants them."""

    streams: int
    deadline_s: float = DOWNLOAD_DEADLINE_S
    window: RangeWindow | None = None
    on_bytes: Callable[[int], None] | None = None
    cancel: threading.Event | None = None


def plan_ranges(size: int, streams: int) -> list[tuple[int, int]]:
    """``streams`` contiguous inclusive byte ranges covering ``[0, size)`` exactly (fewer when
    the file has fewer bytes than streams). The S3R spike's split, now product code."""
    if size <= 0 or streams <= 0:
        raise ValueError(f"size and streams must be positive, got {size}, {streams}")
    count = min(streams, size)
    edges = [size * i // count for i in range(count + 1)]
    return [(edges[i], edges[i + 1] - 1) for i in range(count)]


@dataclass
class _Range:
    start: int
    end: int  # inclusive
    done: int = 0

    @property
    def left(self) -> int:
        return self.end - self.start + 1 - self.done


def _load_ranges(part: Path, size: int, streams: int) -> tuple[list[_Range], str | None]:
    """``(ranges, media_type)``: the kept progress when ``part`` and its sidecar describe this
    very file and split; otherwise a fresh plan over a fresh ``part`` of ``size`` bytes (a
    stale or foreign sidecar is never trusted: resuming onto it would splice two files)."""
    sidecar = part.with_name(RANGES_NAME)
    doc = read_json(sidecar) if part.exists() else None
    plan = plan_ranges(size, streams)
    if doc is not None and doc.get("size") == size and part.stat().st_size == size:
        kept, media_type = doc.get("ranges"), doc.get("media_type")
        shaped = isinstance(kept, list) and all(isinstance(r, list) and len(r) == 3 for r in kept)
        if (
            shaped
            and [r[:2] for r in kept] == [list(p) for p in plan]
            and (media_type is None or isinstance(media_type, str))
        ):
            done = [r[2] for r in kept]
            if all(
                isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= e - s + 1
                for d, (s, e) in zip(done, plan, strict=True)
            ):
                return [_Range(s, e, d) for (s, e), d in zip(plan, done, strict=True)], media_type
    sidecar.unlink(missing_ok=True)
    with part.open("wb") as out:
        out.truncate(size)
    return [_Range(s, e) for s, e in plan], None


def _save_ranges(part: Path, size: int, ranges: list[_Range], media_type: str | None) -> None:
    write_json(
        part.with_name(RANGES_NAME),
        {
            "size": size,
            "media_type": media_type,
            "ranges": [[r.start, r.end, r.done] for r in ranges],
        },
    )


def _range_status(response: httpx.Response, offset: int, end: int, size: int) -> None:
    """A range answer must be exactly the bytes asked for, else the typed refusal."""
    if response.status_code in (401, 403):
        raise PeerUsbError("peer_refused", f"the peer refused the audio ({response.status_code})")
    if response.status_code == 404:
        raise PeerUsbError("VUSB_NOT_SHARED", "the peer does not lend this track (404)")
    if response.status_code != 206:
        raise PeerUsbError("VUSB_PEER_ERROR", f"the peer answered {response.status_code} to a byte range")
    if response.headers.get("content-range", "") != f"bytes {offset}-{end}/{size}":
        raise PeerUsbError(
            "VUSB_PEER_ERROR",
            f"the peer answered range {response.headers.get('content-range')!r}, asked bytes {offset}-{end}/{size}",
        )


@dataclass
class _Transfer:
    """Shared state of one parallel download: progress, the first hard failure, a stop flag."""

    part: Path
    size: int
    ranges: list[_Range]
    deadline: float
    control: FetchControl
    on_bytes: Callable[[int], None] | None
    lock: threading.Lock = field(default_factory=threading.Lock)
    stop: threading.Event = field(default_factory=threading.Event)
    failure: PeerUsbError | None = None
    media_type: str | None = None
    reopens: int = 0

    def fail(self, exc: PeerUsbError) -> None:
        with self.lock:
            if self.failure is None:
                self.failure = exc
        self.stop.set()

    def over(self, cancel: threading.Event | None) -> bool:
        return self.stop.is_set() or time.monotonic() > self.deadline or (cancel is not None and cancel.is_set())


def _stream_range(
    url: str, headers: dict[str, str], fd: int, rng: _Range, job: _Transfer, cancel: threading.Event | None
) -> None:
    """Fill one range at its offset; a broken or stalled stream reopens from its last byte
    until the range is complete, the deadline passes, or another range failed hard."""
    with httpx.Client(timeout=RANGE_TIMEOUT_S) as client:
        while rng.left > 0 and not job.over(cancel):
            try:
                _read_range(client, url, headers, fd, rng, job, cancel)
            except httpx.HTTPError:
                with job.lock:
                    job.reopens += 1
            except PeerUsbError as exc:
                job.fail(exc)
                return
            except OSError as exc:
                job.fail(PeerUsbError("VUSB_CACHE_WRITE_FAILED", f"writing {job.part} failed: {exc}"))
                return


def _read_range(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    fd: int,
    rng: _Range,
    job: _Transfer,
    cancel: threading.Event | None,
) -> None:
    """One request for the rest of ``rng`` (no window) or for one window grant of it, its
    bytes written at their offsets; every granted byte is released whether it arrived or not."""
    window = job.control.window
    offset = rng.start + rng.done
    want = rng.left if window is None else min(rng.left, window.chunk_bytes(job.control.streams))
    end = offset + want - 1
    if window is not None:
        window.acquire(want, cancel)
    got = 0
    try:
        with client.stream("GET", url, headers={**headers, "Range": f"bytes={offset}-{end}"}) as response:
            _range_status(response, offset, end, job.size)
            media_type = served_media_type(response.headers.get("content-type", ""))
            if not media_type.startswith("audio/"):
                raise PeerUsbError(
                    "VUSB_NOT_AUDIO", f"the peer answered {response.headers.get('content-type')!r} for audio"
                )
            with job.lock:
                if job.media_type is None:
                    job.media_type = media_type
            for chunk in response.iter_bytes():
                if got + len(chunk) > want:
                    raise PeerUsbError("VUSB_FILE_TOO_LARGE", f"the peer sent past byte {end} of range {offset}-{end}")
                os.pwrite(fd, chunk, rng.start + rng.done)
                rng.done += len(chunk)
                got += len(chunk)
                if window is not None:
                    window.release(len(chunk))
                if job.on_bytes is not None:
                    job.on_bytes(len(chunk))
                if job.over(cancel):
                    return
    finally:
        if window is not None and got < want:
            window.release(want - got)


def download_ranges(
    url: str, headers: dict[str, str], part: Path, *, size: int, control: FetchControl
) -> tuple[str, int]:
    """Fill ``part`` (``size`` bytes, known up front) from ``url`` as ``control.streams`` parallel Range
    requests written at their offsets, resuming each range from its kept progress
    (``audio.ranges.json``). Returns ``(media_type, reopened_streams)``. A deadline or a
    cancel keeps the ``.part`` and its progress for the next attempt and raises
    ``VUSB_PEER_UNREACHABLE``; a hard refusal from any range stops every range and raises."""
    if size > VUSB_FILE_MAX_BYTES:
        raise PeerUsbError("VUSB_FILE_TOO_LARGE", f"the peer offers {size} bytes, over the {VUSB_FILE_MAX_BYTES} cap")
    on_bytes, cancel, deadline_s = control.on_bytes, control.cancel, control.deadline_s
    ranges, kept_media_type = _load_ranges(part, size, control.streams)
    if on_bytes is not None:
        on_bytes(sum(r.done for r in ranges))
    job = _Transfer(part, size, ranges, time.monotonic() + deadline_s, control, on_bytes, media_type=kept_media_type)
    fd = os.open(part, os.O_WRONLY)
    try:
        workers = [
            threading.Thread(
                target=_stream_range, args=(url, headers, fd, r, job, cancel), daemon=True, name=f"booth-range-{i}"
            )
            for i, r in enumerate(ranges)
            if r.left > 0
        ]
        for worker in workers:
            worker.start()
        while any(w.is_alive() for w in workers):
            for worker in workers:
                worker.join(timeout=RANGES_SAVE_S / len(workers))
            _save_ranges(part, size, ranges, job.media_type)
    finally:
        os.close(fd)
    _save_ranges(part, size, ranges, job.media_type)
    if job.failure is not None:
        if job.failure.code == "VUSB_FILE_TOO_LARGE":
            part.unlink(missing_ok=True)
            part.with_name(RANGES_NAME).unlink(missing_ok=True)
        raise job.failure
    missing = sum(r.left for r in ranges)
    if missing:
        why = "was cancelled" if cancel is not None and cancel.is_set() else f"outlived {deadline_s:.0f} s"
        raise PeerUsbError(
            "VUSB_PEER_UNREACHABLE", f"the download {why} with {missing} of {size} bytes missing (kept for resume)"
        )
    if job.media_type is None:
        raise RuntimeError(f"{part} completed with no media type recorded")
    return job.media_type, job.reopens


def _verify_or_drop(part: Path, sha256: str, media_type: str) -> str:
    """The whole-file sha256 of ``part`` when it is ``sha256`` (or its tag-free payload is),
    else the partial and its progress are dropped (never resumed onto) and
    ``VUSB_HASH_MISMATCH`` raised."""
    digest = normalize_hash(sha256_file(part))
    try:
        verified = _verify(part, digest, [sha256], media_type)
    except PeerUsbError:
        part.unlink(missing_ok=True)
        part.with_name(RANGES_NAME).unlink(missing_ok=True)
        raise
    if not verified:
        raise RuntimeError("a booth transfer always names a hash")
    return digest


def ensure_ranged_audio(
    root: Path,
    lender_id: str,
    stable_id: str,
    *,
    peer: Callable[[], tuple[str, dict[str, str]]],
    sha256: str,
    size_bytes: int,
    max_bytes: int,
    control: FetchControl,
) -> CachedAudio:
    """``ensure_audio`` for a file whose size and sha256 are known up front (a committed booth
    ``load``): fetched as ``streams`` parallel ranges, whole-file sha256 verified BEFORE it is
    cached (a mismatch drops the ``.part`` and raises ``VUSB_HASH_MISMATCH``). Same entry
    lock, admission and eviction as ``ensure_audio``, against ``root``'s own ``max_bytes``."""
    entry = entry_dir(root, lender_id, stable_id)
    hit = cached_audio(entry)
    if hit is not None and hit.verified:
        return hit
    try:
        with _entry_lock(entry):
            hit = cached_audio(entry)
            if hit is not None and hit.verified:
                return hit
            (entry / AUDIO_NAME).unlink(missing_ok=True)
            (entry / f"{AUDIO_NAME}.meta.json").unlink(missing_ok=True)
            part = entry / f"{AUDIO_NAME}.part"
            with _admitted(root, entry, size_bytes, max_bytes):
                url, headers = peer()
                media_type, _reopens = download_ranges(url, headers, part, size=size_bytes, control=control)
                digest = _verify_or_drop(part, sha256, media_type)
                part.with_name(RANGES_NAME).unlink(missing_ok=True)
                _finalize(
                    entry, part, {"media_type": media_type, "size": size_bytes, "sha256": digest, "verified": True}
                )
                audio = cached_audio(entry)
                if audio is None:
                    raise RuntimeError(f"{entry} lost its audio right after writing it")
                return audio
    finally:
        evict(root, max_bytes, keep=entry)
