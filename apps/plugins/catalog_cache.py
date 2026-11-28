"""Verified catalog cache storage, replay floors and refresh locking."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from apps.plugins.catalog_index import (
    MAX_CACHE_BYTES,
    MAX_INDEX_BYTES,
    MAX_SIGNATURE_BYTES,
    Catalog,
    CatalogError,
    CatalogRead,
    Fetcher,
    parse_index,
)
from apps.plugins.manifest import is_sha256
from apps.plugins.regular import open_regular_file
from apps.plugins.state import write_atomic


class CatalogCache:
    """Last verified index per channel, one file per channel under ``<plugins-dir>/catalog/``.

    Payload, signature and fetch time live in ONE file written in one atomic
    step, so a crash or an overlapping refresh can never pair one index with
    another's signature. A mismatched pair would fail verification at boot,
    and boot would then run without that channel's blocklist.
    """

    def __init__(self, plugins_dir: Path) -> None:
        self.root = plugins_dir / "catalog"

    def _path(self, channel: str) -> Path:
        return self.root / f"{channel}.cache.json"

    def _unlinked(self, channel: str) -> Path:
        """The cache file, refused when it or a folder above it is a link.

        A link written through would land outside the plugins folder; one read
        through could restore an older, still validly signed index from before a
        blocklist entry.
        """
        path = self._path(channel)
        if any(p.is_symlink() for p in (self.root.parent, self.root, path)):
            raise CatalogError("unsafe-cache", f"{self.root} is or holds a symlink; refusing to use it")
        return path

    def store(self, channel: str, payload: bytes, signature: bytes, now: float) -> None:
        self._unlinked(channel)
        body = {
            "fetched_at": now,
            "signature": base64.b64encode(signature).decode("ascii"),
            "payload": base64.b64encode(payload).decode("ascii"),
        }
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            write_atomic(self._path(channel), json.dumps(body).encode("utf-8"))
        except OSError as exc:  # a full or read-only disk, or a file where the folder goes: a fault, not a 500
            raise CatalogError("cache-write-failed", f"could not save the {channel} catalog: {exc}") from exc

    def _newest_path(self, channel: str) -> Path:
        """The replay-floor record, refused like the cache when it or a folder above it is a link.

        Read through a link, an older valid record would lower the floor and let
        a cache the newer index replaced stand in for it again.
        """
        path = self.root / f"{channel}.newest.json"
        if any(p.is_symlink() for p in (self.root.parent, self.root, path)):
            raise CatalogError("unsafe-cache", f"{path} is or sits under a symlink; refusing to use it")
        return path

    def newest(self, channel: str) -> tuple[datetime, str] | None:
        """The newest generation ever verified here (signing time, payload sha256), or None.

        Kept apart from the cache file and only ever raised, so losing or
        corrupting the cache cannot let an older signed index back in. None
        only when no record exists: a linked record raises ``unsafe-cache`` and
        an unreadable or malformed one ``bad-cache``, since reading either as
        no record would lower the floor (fail closed).
        """
        path = self._newest_path(channel)
        try:
            with open_regular_file(path) as handle:
                raw = json.loads(handle.read(4096))
            stamp = datetime.fromisoformat(raw["generated_at"])
            digest = raw["sha256"]
        except (FileNotFoundError, NotADirectoryError):  # no record, or no catalog folder to hold one
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise CatalogError(
                "bad-cache", f"{path} is unreadable ({exc}); delete it to reset the replay floor"
            ) from exc
        if stamp.tzinfo is None or not is_sha256(digest):
            raise CatalogError("bad-cache", f"{path} is malformed; delete it to reset the replay floor")
        return stamp, digest

    def raise_newest(self, channel: str, generated_at: str, payload: bytes) -> None:
        self._unlinked(channel)
        current = self.newest(channel)
        if current is not None and current[0] >= datetime.fromisoformat(generated_at):
            return
        body = {"generated_at": generated_at, "sha256": hashlib.sha256(payload).hexdigest()}
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            write_atomic(self._newest_path(channel), json.dumps(body).encode("utf-8"))
        except OSError as exc:
            raise CatalogError("cache-write-failed", f"could not record the newest {channel} catalog: {exc}") from exc

    def load(self, channel: str) -> tuple[bytes, bytes, float] | None:
        """The cached generation, or None. An unreadable cache raises a named CatalogError.

        The cache is read at boot, so a corrupt file must become a channel
        fault, never an exception that stops the engine starting.
        """
        path = self._unlinked(channel)
        if not path.exists():
            return None
        try:
            with open_regular_file(path) as handle:
                return _decode_cache(handle.read(MAX_CACHE_BYTES + 1))
        except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, binascii.Error) as exc:
            raise CatalogError("bad-cache", f"cached {channel} catalog is unreadable: {exc}") from exc


def _decode_cache(data: bytes) -> tuple[bytes, bytes, float]:
    if len(data) > MAX_CACHE_BYTES:
        raise ValueError(f"larger than the {MAX_CACHE_BYTES}-byte limit for a cached index")
    raw = json.loads(data.decode("utf-8"))
    stamp = raw["fetched_at"]
    if not isinstance(stamp, int | float) or isinstance(stamp, bool) or not math.isfinite(stamp):
        raise TypeError(f"fetched_at is {stamp!r}")
    try:  # the page formats it as a date, so it must be one
        datetime.fromtimestamp(stamp, tz=UTC)
    except (OverflowError, OSError) as exc:
        raise ValueError(f"fetched_at {stamp!r} is not a representable time") from exc
    payload = base64.b64decode(raw["payload"], validate=True)
    signature = base64.b64decode(raw["signature"], validate=True)
    # The same caps a fetch applies: past them no receipt written from this cache could verify at boot.
    if len(payload) > MAX_INDEX_BYTES or len(signature) > MAX_SIGNATURE_BYTES:
        raise ValueError("cached index or signature is larger than any signed one a fetch accepts")
    return payload, signature, float(stamp)


_CHANNEL_LOCKS: dict[Path, threading.Lock] = {}
_CHANNEL_LOCKS_GUARD = threading.Lock()


def _channel_lock(cache: CatalogCache, channel: str) -> threading.Lock:
    """One lock per cache file, shared by every CatalogCache pointing at it."""
    key = cache._path(channel).resolve()
    with _CHANNEL_LOCKS_GUARD:
        return _CHANNEL_LOCKS.setdefault(key, threading.Lock())


def _replayed(
    channel: str, cache: CatalogCache, fetched: Catalog, payload: bytes, trusted: Mapping[str, str] | None
) -> CatalogError | None:
    """A ``rollback`` fault when ``fetched`` was signed before an index already verified here.

    An old index is still validly signed, so without this a replay could undo a
    blocklist entry. The floor is the verified cache and the newest generation
    ever recorded, which outlives a lost or corrupted cache.
    """
    digest = hashlib.sha256(payload).hexdigest()
    for floor in (_cached_floor(channel, cache, trusted), cache.newest(channel)):
        fault = _older_than(channel, fetched, digest, floor)
        if fault is not None:
            return fault
    return None


def _cached_floor(channel: str, cache: CatalogCache, trusted: Mapping[str, str] | None) -> tuple[datetime, str] | None:
    """The verified cache's signing time and payload sha256; an unreadable cache is no evidence."""
    try:
        cached = cache.load(channel)
        if cached is None:
            return None
        previous = parse_index(cached[0], cached[1], channel, trusted=trusted)
    except CatalogError:
        return None
    return previous.generated, hashlib.sha256(cached[0]).hexdigest()


def _older_than(channel: str, fetched: Catalog, digest: str, floor: tuple[datetime, str] | None) -> CatalogError | None:
    if floor is None or fetched.generated > floor[0]:
        return None
    if fetched.generated == floor[0]:
        if digest == floor[1]:
            return None  # the same generation served again
        # Two different indexes signed at one instant: the order is unknowable,
        # so keep the one already verified rather than let a replay win.
        return CatalogError(
            "rollback",
            f"the {channel} index served now has the same signing time ({fetched.generated_at}) as the "
            "one already verified here but different content; keeping the cached one",
        )
    return CatalogError(
        "rollback",
        f"the {channel} index served now was signed at {fetched.generated_at}, before the one "
        f"already verified here ({floor[0].isoformat()}); keeping the newer one",
    )


def _refresh(
    channel: str,
    url: str,
    cache: CatalogCache,
    fetch: Fetcher,
    trusted: Mapping[str, str] | None,
    now: Callable[[], float],
) -> CatalogRead | CatalogError:
    """Fetch and verify the index; cache and return it, or return why not."""
    try:
        payload = fetch(url)
        signature = fetch(url + ".sig", max_bytes=MAX_SIGNATURE_BYTES)  # what a receipt may hold
        catalog = parse_index(payload, signature, channel, trusted=trusted)
    except CatalogError as exc:
        return exc
    # Compare and store as one step: two overlapping refreshes must not both
    # pass the check against the same cache and then the older one write last.
    with _channel_lock(cache, channel):
        try:
            rollback = _replayed(channel, cache, catalog, payload, trusted)
        except CatalogError as exc:  # a linked replay-floor record
            return exc
        if rollback is not None:
            return rollback
        stamp = now()
        try:
            # The floor first: a cache served without it would be lost evidence if that cache went.
            cache.raise_newest(channel, catalog.generated_at, payload)
            cache.store(channel, payload, signature, stamp)
        except CatalogError as exc:
            return exc
    return CatalogRead(channel, url, catalog, None, stamp, stale=False, payload=payload, signature=signature)


def _behind_record(channel: str, cache: CatalogCache, catalog: Catalog, payload: bytes) -> CatalogError | None:
    """A ``stale-cache`` fault when the cache is older than the newest generation recorded here.

    A newer index verified here whose cache write then failed: the old cache
    must not stand in for it, or a version that index revoked loads again.
    """
    try:
        newest = cache.newest(channel)
    except CatalogError as exc:  # a linked record: fail closed
        return exc
    if newest is None or catalog.generated > newest[0]:
        return None
    if (catalog.generated, hashlib.sha256(payload).hexdigest()) == newest:
        return None
    return CatalogError(
        "stale-cache",
        f"the cached {channel} index (signed {catalog.generated_at}) is older than the newest one verified "
        f"here ({newest[0].isoformat()}), which was never cached; refresh the store",
    )
