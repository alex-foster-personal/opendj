"""Shared signed catalog models, constants and index validation."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from apps.plugins.listing import Listing, ListingError, listing_from_dict
from apps.plugins.manifest import (
    CHANNELS,
    ManifestError,
    PluginManifest,
    is_plugin_id,
    is_semver,
    is_sha256,
    manifest_from_dict,
)
from apps.plugins.signing import SignatureError, verify

CATALOG_BASE_URL: str = "https://raw.githubusercontent.com/maintainer/opendj-store/main/index"
CATALOG_URL_ENV: str = "MDT_PLUGIN_CATALOG_URL"
INDEX_SCHEMA: int = 1
FETCH_TIMEOUT_S: float = 10.0
MAX_INDEX_BYTES: int = 4 * 1024 * 1024
#: A cache file holds one index and its signature, base64 (4/3 larger) in JSON;
#: anything bigger is not one this build wrote, so it is refused before reading.
MAX_CACHE_BYTES: int = 2 * MAX_INDEX_BYTES
#: A detached signature is a small JSON document (key id plus one signature); install receipts hold it to this too.
MAX_SIGNATURE_BYTES: int = 64 * 1024


class Fetcher(Protocol):
    """``fetch(url, max_bytes=...) -> bytes``; raises :class:`CatalogFetchError`."""

    def __call__(self, url: str, *, max_bytes: int = ...) -> bytes: ...


class CatalogError(ValueError):
    """An index that cannot be used. ``code`` is stable wire vocabulary."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class CatalogFetchError(CatalogError):
    pass


@dataclass(frozen=True)
class CatalogEntry:
    manifest: PluginManifest
    archive_url: str
    archive_sha256: str
    archive_size: int
    listing: Listing


@dataclass(frozen=True)
class BlockedVersion:
    plugin_id: str
    versions: tuple[str, ...]  # empty means every version
    reason: str

    def blocks(self, plugin_id: str, version: str) -> bool:
        return plugin_id == self.plugin_id and (not self.versions or version in self.versions)


@dataclass(frozen=True)
class Catalog:
    channel: str
    key_id: str
    generated_at: str
    entries: tuple[CatalogEntry, ...]
    blocklist: tuple[BlockedVersion, ...]

    @property
    def generated(self) -> datetime:
        """When the index was signed; parse_index only accepts a zoned ISO-8601 stamp."""
        return datetime.fromisoformat(self.generated_at)

    def find(self, plugin_id: str) -> CatalogEntry | None:
        for entry in self.entries:
            if entry.manifest.plugin_id == plugin_id:
                return entry
        return None


@dataclass(frozen=True)
class CatalogRead:
    """One channel's answer: a catalog, a fault, or a stale catalog plus a fault."""

    channel: str
    url: str
    catalog: Catalog | None
    fault: CatalogError | None = None
    fetched_at: float | None = None
    stale: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    #: The verified index bytes, kept as the install receipt (PLUG-6522f).
    payload: bytes = b""
    signature: bytes = b""


def catalog_base_url(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    return env.get(CATALOG_URL_ENV, CATALOG_BASE_URL).rstrip("/")


def _entry(raw: Any, channel: str) -> CatalogEntry:
    if not isinstance(raw, dict):
        raise CatalogError("bad-index", "an index entry must be an object")
    _known_keys(raw, _ENTRY_KEYS, "an index entry")
    try:
        manifest = manifest_from_dict(raw.get("manifest"))
    except ManifestError as exc:
        raise CatalogError("bad-index", f"entry manifest refused: {exc}") from exc
    if manifest.channel != channel:
        raise CatalogError(
            "bad-index",
            f"{manifest.plugin_id} is a {manifest.channel!r} plugin listed in the {channel!r} index",
        )
    url = raw.get("archive_url")
    digest = raw.get("archive_sha256")
    size = raw.get("archive_size")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise CatalogError("bad-index", f"{manifest.plugin_id}: archive_url must be https://")
    if not is_sha256(digest):  # a typo here signs an archive nothing can ever match
        raise CatalogError("bad-index", f"{manifest.plugin_id}: archive_sha256 must be lowercase hex sha256")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise CatalogError("bad-index", f"{manifest.plugin_id}: archive_size missing")
    return CatalogEntry(manifest, url, digest, size, _listing(raw, manifest, channel))


def _listing(raw: dict[str, Any], manifest: PluginManifest, channel: str) -> Listing:
    try:
        listing = listing_from_dict(raw.get("listing"), manifest.plugin_id)
    except ListingError as exc:
        raise CatalogError("bad-index", f"{manifest.plugin_id}: {exc}") from exc
    if listing.status == "experiment" and channel != "labs":
        raise CatalogError("bad-index", f"{manifest.plugin_id}: an experiment is listed only in labs")
    provider = manifest.provider
    if provider is not None:
        if listing.capability_kind is None:
            raise CatalogError("bad-index", f"{manifest.plugin_id}: a provider listing must carry capability_kind")
        if listing.capability_kind != provider.capability_kind:
            raise CatalogError(
                "bad-index",
                f"{manifest.plugin_id}: listing capability_kind {listing.capability_kind!r} "
                f"does not match manifest {provider.capability_kind!r}",
            )
        if listing.store_surface == "stable-api" and provider.capability_kind not in ("API", "MCP"):
            raise CatalogError(
                "bad-index",
                f"{manifest.plugin_id}: listing must not read as stable-api for {provider.capability_kind!r}",
            )
    elif listing.capability_kind is not None:
        raise CatalogError("bad-index", f"{manifest.plugin_id}: capability_kind belongs only on provider listings")
    return listing


def _blocked(raw: Any) -> BlockedVersion:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        raise CatalogError("bad-index", "a blocklist row needs an 'id'")
    _known_keys(raw, _BLOCK_KEYS, "a blocklist row")
    versions = raw.get("versions", [])
    reason = raw.get("reason")
    if not isinstance(versions, list) or not all(isinstance(v, str) for v in versions):
        raise CatalogError("bad-index", "blocklist 'versions' must be a list of strings")
    # A typo here ("v1.0.0", "OpenDJ.x") would sign a revocation that matches nothing.
    if not is_plugin_id(raw["id"]):
        raise CatalogError("bad-index", f"blocklist id {raw['id']!r} is not a plugin id")
    bad = [v for v in versions if not is_semver(v)]
    if bad:
        raise CatalogError("bad-index", f"blocklist {raw['id']}: {bad!r} is not semver")
    if not isinstance(reason, str) or not reason.strip():
        raise CatalogError("bad-index", "a blocklist row needs a 'reason'")
    return BlockedVersion(raw["id"], tuple(versions), reason)


def _index_body(payload: bytes, channel: str) -> dict[str, Any]:
    """The verified bytes as a JSON object of this schema and channel."""
    try:
        raw = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CatalogError("bad-index", f"index is not UTF-8 JSON: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("schema") != INDEX_SCHEMA:
        raise CatalogError("bad-index", f"index schema must be {INDEX_SCHEMA}")
    if raw.get("channel") != channel:
        raise CatalogError("bad-index", f"index says channel {raw.get('channel')!r}, fetched as {channel!r}")
    _known_keys(raw, _INDEX_KEYS, "the index")
    return raw


#: Every key a signed index, entry and blocklist row may carry. Anything else is
#: refused, so a misspelled "blocklist" cannot sign as no revocations at all.
_INDEX_KEYS = frozenset({"schema", "channel", "generated_at", "plugins", "blocklist"})
_ENTRY_KEYS = frozenset({"manifest", "archive_url", "archive_sha256", "archive_size", "listing"})
_BLOCK_KEYS = frozenset({"id", "versions", "reason"})


def _known_keys(raw: Mapping[str, Any], allowed: frozenset[str], where: str) -> None:
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise CatalogError("bad-index", f"{where} has unknown keys {unknown}")


def parse_index(
    payload: bytes,
    signature: bytes,
    channel: str,
    *,
    trusted: Mapping[str, str] | None = None,
) -> Catalog:
    """Verify, then parse. Verification first, so unsigned bytes are never parsed."""
    if channel not in CHANNELS:
        raise CatalogError("bad-channel", f"unknown channel {channel!r}")
    try:
        key_id = verify(payload, signature, trusted=trusted)
    except SignatureError as exc:
        raise CatalogError(exc.code, str(exc)) from exc
    raw = _index_body(payload, channel)
    plugins = raw.get("plugins")
    blocklist = raw.get("blocklist", [])
    if not isinstance(plugins, list) or not isinstance(blocklist, list):
        raise CatalogError("bad-index", "'plugins' and 'blocklist' must be lists")
    entries = tuple(_entry(item, channel) for item in plugins)
    ids = [e.manifest.plugin_id for e in entries]
    if len(set(ids)) != len(ids):
        raise CatalogError("bad-index", "the index lists one plugin id twice")
    return Catalog(
        channel=channel,
        key_id=key_id,
        generated_at=_generated_at(raw),
        entries=entries,
        blocklist=tuple(_blocked(item) for item in blocklist),
    )


def _generated_at(raw: Mapping[str, Any]) -> str:
    """The signing time: required, so a refresh can refuse an older, replayed index."""
    stamp = raw.get("generated_at")
    if not isinstance(stamp, str) or not _zoned(stamp):
        raise CatalogError("bad-index", f"'generated_at' must be an ISO-8601 time with a zone, not {stamp!r}")
    return stamp


def _zoned(stamp: str) -> bool:
    try:
        return datetime.fromisoformat(stamp).tzinfo is not None
    except ValueError:
        return False
