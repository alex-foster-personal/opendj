"""The signed store index: what can be installed, and what must be disabled.

ONE INDEX PER CHANNEL, at ``<base>/<channel>.json`` with a detached
``<channel>.json.sig`` (:mod:`apps.plugins.signing`). The base is
:data:`CATALOG_BASE_URL`, the public ``opendj-store`` repository the proposal
on fleet-af #334 names; like the updater endpoint, it is a compiled-in
constant, and a different base only comes from ``MDT_PLUGIN_CATALOG_URL`` for
a lane or test. A different base cannot widen trust: the bytes must still be
signed by a compiled-in key.

The index pins each archive by sha256 and each manifest by its parsed
content, so an archive host can serve only what the signed index named
(PLUG-6522b). It also carries the signed ``blocklist`` the scanning doc asks
for: an installed plugin version on it is disabled at the next boot
(PLUG-6522f).

NO SILENT EMPTY STORE. A catalog that could not be fetched, verified or
parsed is a named fault carrying the URL and the reason. An empty list is
only ever reported for a verified index that lists nothing. Offline, the last
verified copy is served from the cache, re-verified on every read, and
labeled with when it was fetched.

Requirements (mini-PRD):
  * ✔︎ ✅ 🎯 an index whose signature fails is refused and NOT cached.
    [if] a tampered index reaches the cache [then ⛔️]
  * ✔︎ ✅ 🎯 an entry whose manifest names a different channel than the index
    is refused. [if] a labs entry can ride the stable index [then ⛔️]
  * ✔︎ ✅ 🎯 fetch failure with a verified cache serves the cache, marked
    stale, with the fault attached. [if] stale data reads as fresh [then ⛔️]
"""

# ruff: noqa: F401 - Re-export the original catalog import surface.

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from apps.plugins.catalog_cache import (
    _CHANNEL_LOCKS,
    _CHANNEL_LOCKS_GUARD,
    CatalogCache,
    _behind_record,
    _cached_floor,
    _channel_lock,
    _decode_cache,
    _older_than,
    _refresh,
    _replayed,
)
from apps.plugins.catalog_index import (
    _BLOCK_KEYS,
    _ENTRY_KEYS,
    _INDEX_KEYS,
    CATALOG_BASE_URL,
    CATALOG_URL_ENV,
    FETCH_TIMEOUT_S,
    INDEX_SCHEMA,
    MAX_CACHE_BYTES,
    MAX_INDEX_BYTES,
    MAX_SIGNATURE_BYTES,
    BlockedVersion,
    Catalog,
    CatalogEntry,
    CatalogError,
    CatalogFetchError,
    CatalogRead,
    Fetcher,
    _blocked,
    _entry,
    _generated_at,
    _index_body,
    _known_keys,
    _listing,
    _zoned,
    catalog_base_url,
    parse_index,
)
from apps.plugins.listing import (
    MAX_SCREENSHOT_BYTES,
    Listing,
    ListingError,
    Screenshot,
    listing_from_dict,
    sniff_media_type,
)
from apps.plugins.manifest import (
    CHANNELS,
    ManifestError,
    PluginManifest,
    is_plugin_id,
    is_semver,
    is_sha256,
    manifest_from_dict,
)
from apps.plugins.regular import open_regular_file
from apps.plugins.signing import NO_TRUSTED_KEY_MESSAGE, TRUSTED_STORE_KEYS, SignatureError, verify
from apps.plugins.state import write_atomic


def http_fetch(url: str, *, max_bytes: int = MAX_INDEX_BYTES) -> bytes:
    """The production fetcher: bounded, https only, every failure named."""
    import httpx

    if not url.startswith("https://"):
        raise CatalogFetchError("fetch-failed", f"refusing non-https catalog URL {url}")
    try:
        with (
            httpx.Client(timeout=FETCH_TIMEOUT_S, follow_redirects=True) as client,
            client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response,
        ):
            if response.status_code != 200:
                raise CatalogFetchError("http-status", f"{url} answered HTTP {response.status_code}")
            encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
            if encoding not in {"", "identity"}:
                # A tiny compressed body can inflate past any cap before a decoded chunk is
                # seen, so an encoded body is refused and only raw bytes are ever read.
                raise CatalogFetchError(
                    "encoded-body", f"{url} sent a {encoding}-encoded body; only plain bodies are read"
                )
            return read_bounded(response.iter_raw(), url, max_bytes)
    except httpx.HTTPError as exc:
        raise CatalogFetchError("unreachable", f"{url}: {exc}") from exc


def read_bounded(chunks: Iterable[bytes], url: str, max_bytes: int) -> bytes:
    """Join a streamed body, stopping at the first chunk past ``max_bytes``.

    The host is not trusted until the signature checks, so an oversized or
    endless body is refused as it arrives rather than after it is buffered.
    """
    body = bytearray()
    for chunk in chunks:
        body += chunk
        if len(body) > max_bytes:
            raise CatalogFetchError("too-large", f"{url} is larger than {max_bytes} bytes")
    return bytes(body)


def read_channel(
    channel: str,
    cache: CatalogCache,
    *,
    fetch: Fetcher = http_fetch,
    base_url: str | None = None,
    refresh: bool = True,
    trusted: Mapping[str, str] | None = None,
    now: Callable[[], float] = time.time,
) -> CatalogRead:
    """Fetch (unless ``refresh`` is False), verify, cache; fall back to the cache."""
    url = f"{base_url or catalog_base_url()}/{channel}.json"
    if not (TRUSTED_STORE_KEYS if trusted is None else trusted):
        # Nothing could be verified, so do not touch the network or the cache.
        return CatalogRead(channel, url, None, CatalogError("no-trusted-key", NO_TRUSTED_KEY_MESSAGE))
    fault: CatalogError | None = None
    if refresh:
        fresh = _refresh(channel, url, cache, fetch, trusted, now)
        if isinstance(fresh, CatalogRead):
            return fresh
        fault = fresh
    try:
        cached = cache.load(channel)
    except CatalogError as exc:  # the cache's own fault: reconnecting cannot repair a damaged cache
        return CatalogRead(channel, url, None, exc)
    if cached is None:
        return CatalogRead(
            channel,
            url,
            None,
            fault or CatalogError("not-fetched", f"no {channel} catalog has been fetched yet"),
        )
    payload, signature, stamp = cached
    try:
        catalog = parse_index(payload, signature, channel, trusted=trusted)
    except CatalogError as exc:
        return CatalogRead(channel, url, None, exc)
    stale = _behind_record(channel, cache, catalog, payload)
    if stale is not None:
        return CatalogRead(channel, url, None, stale)
    return CatalogRead(
        channel, url, catalog, fault, stamp, stale=fault is not None, payload=payload, signature=signature
    )


def read_screenshot(
    shot: Screenshot,
    media_dir: Path,
    *,
    fetch: Fetcher = http_fetch,
    base_url: str | None = None,
) -> bytes:
    """The screenshot's bytes, verified against the signed listing (PLUG-6522k).

    Cached by sha256 under ``media_dir``; a cached file is re-hashed on every
    read, so a file changed on disk is refetched rather than served.
    """
    cached = media_dir / f"{shot.sha256}.{shot.path.rsplit('.', 1)[1]}"
    # A linked media folder, catalog folder or cached file would read and write outside the plugins tree.
    for probe in (media_dir.parent.parent, media_dir.parent, media_dir, cached):
        if probe.is_symlink():
            raise CatalogError("unsafe-cache", f"{probe} is a symlink; refusing to cache screenshots through it")
    held = _read_cached(cached)
    if held is not None and hashlib.sha256(held).hexdigest() == shot.sha256:
        return held
    url = f"{base_url or catalog_base_url()}/{shot.path}"
    data = fetch(url, max_bytes=MAX_SCREENSHOT_BYTES)
    if len(data) != shot.size or hashlib.sha256(data).hexdigest() != shot.sha256:
        raise CatalogError("media-mismatch", f"{url} does not match its signed sha256 and size")
    if sniff_media_type(data) != shot.media_type:
        raise CatalogError("media-mismatch", f"{url} is not the {shot.media_type} its listing names")
    # A unique temp name per writer: the store page asks for the same image
    # from several cards at once, and a shared name lost the race (replace of
    # a temp another request had already moved).
    try:
        media_dir.mkdir(parents=True, exist_ok=True)
        write_atomic(cached, data)
    except OSError as exc:
        raise CatalogError("cache-write-failed", f"could not cache the screenshot at {cached}: {exc}") from exc
    return data


def _read_cached(cached: Path) -> bytes | None:
    """The cached screenshot's bytes, None when none is cached; any other filesystem error is a named fault.

    Reads at most one byte past the screenshot cap: a larger file cannot be a
    signed screenshot, so it reads as not cached and is refetched over.
    """
    try:
        with open_regular_file(cached) as handle:
            data = handle.read(MAX_SCREENSHOT_BYTES + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CatalogError("cache-read-failed", f"could not read the cached screenshot at {cached}: {exc}") from exc
    return data if len(data) <= MAX_SCREENSHOT_BYTES else None
