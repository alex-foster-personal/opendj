"""PLUG-6522b / PLUG-6522f: only signed catalogs are believed; archives must match them.

[if] an index is unsigned, mis-signed or an archive differs from its signed entry [then] nothing installs, [else stop].
"""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import sys
import threading
import time
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apps.plugins.catalog import (
    CatalogCache,
    CatalogError,
    CatalogFetchError,
    parse_index,
    read_bounded,
    read_channel,
)
from apps.plugins.installer import (
    InstallError,
    install_archive,
    install_dir,
    install_directory,
    read_installed_manifest,
    verify_installed,
    verify_receipt,
)
from apps.plugins.manifest import ManifestError, check_archive_path, parse_manifest
from tests.plugins.plugin_kit import (
    BASE,
    BuiltPlugin,
    LocalStore,
    module_plugin,
    restore_apps_path,  # noqa: F401  (autouse fixture)
    symlink_or_skip,
)

pytestmark = [pytest.mark.requirement(r) for r in ("PLUG-6522b", "PLUG-6522f")]
from tests.plugins.catalog_and_install_support import (
    REPO_ROOT,
    _ARCHIVE_SHA_CAPPED,
    _CRASH,
    _LOAD_CAPPED,
    _PIPE_READERS,
    _STATE_CAPPED,
    _VERIFY_CAPPED,
    _entry,
    _entry_for,
    _read,
)


def test_a_replayed_older_index_cannot_undo_a_blocklist_entry(tmp_path: Path) -> None:
    """An old index is still validly signed; replaying it would lift a block (Codex on PR #6522)."""
    store = LocalStore()
    old = store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    old_sig = store.blobs[f"{BASE}/stable.json.sig"]
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    assert _read(store, tmp_path).catalog.blocklist  # the newer, blocking index is cached
    store.blobs[f"{BASE}/stable.json"], store.blobs[f"{BASE}/stable.json.sig"] = old, old_sig
    read = _read(store, tmp_path)
    assert read.fault.code == "rollback" and read.stale
    assert read.catalog.blocklist  # still the newer index
    assert _read(store, tmp_path, refresh=False).catalog.blocklist  # and that is what boot reads


@pytest.mark.parametrize("lost", ["cache", "cache-and-record"])
def test_a_lost_cache_does_not_let_a_replayed_older_index_back_in(tmp_path: Path, lost: str) -> None:
    """The cache was the only evidence of the newest generation, so deleting it reopened a replay (Codex on PR #6522)."""
    store = LocalStore()
    old = store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    old_sig = store.blobs[f"{BASE}/stable.json.sig"]
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    assert _read(store, tmp_path).catalog.blocklist
    (tmp_path / "catalog" / "stable.cache.json").unlink()  # deleted or corrupted
    if lost == "cache-and-record":  # control: with no record at all, the older index is all there is
        (tmp_path / "catalog" / "stable.newest.json").unlink()
    store.blobs[f"{BASE}/stable.json"], store.blobs[f"{BASE}/stable.json.sig"] = old, old_sig
    read = _read(store, tmp_path)
    if lost == "cache-and-record":
        assert read.fault is None and not read.catalog.blocklist
        return
    assert read.fault.code == "rollback" and read.catalog is None
    assert not (tmp_path / "catalog" / "stable.cache.json").exists()  # the replay was never cached for boot


@pytest.mark.parametrize("record", ["writable", "a-folder"])
def test_an_index_is_never_cached_unless_its_generation_is_recorded_first(tmp_path: Path, record: str) -> None:
    """The cache was replaced before the floor; a failed floor write left a cache the floor did not cover (Codex on PR #6522)."""

    class _RecordFails(CatalogCache):
        def raise_newest(self, channel: str, generated_at: str, payload: bytes) -> None:
            raise CatalogError("cache-write-failed", "the record could not be written")

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    cache = (_RecordFails if record == "a-folder" else CatalogCache)(tmp_path)  # a-folder: the record cannot be written
    read = read_channel("stable", cache, fetch=store.fetch, base_url=BASE, trusted=store.trusted)
    cached = (tmp_path / "catalog" / "stable.cache.json").exists()
    if record == "writable":  # control
        assert read.fault is None and cached and (tmp_path / "catalog" / "stable.newest.json").is_file()
        return
    assert read.fault is not None and read.fault.code == "cache-write-failed" and read.catalog is None and not cached


@pytest.mark.parametrize("cache", ["newest", "left-behind"])
def test_a_cache_older_than_the_recorded_generation_is_never_read(tmp_path: Path, cache: str) -> None:
    """The floor was raised but the cache write failed; boot then read the older cache (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    assert _read(store, tmp_path).fault is None
    old_cache = (tmp_path / "catalog" / "stable.cache.json").read_bytes()
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    assert _read(store, tmp_path).catalog.blocklist
    if cache == "left-behind":  # the newer index was recorded, then replacing the cache failed
        (tmp_path / "catalog" / "stable.cache.json").write_bytes(old_cache)
    read = _read(store, tmp_path, refresh=False)
    if cache == "newest":  # control: the cache that matches the record is read
        assert read.fault is None and read.catalog.blocklist
        return
    assert read.catalog is None and read.fault.code == "stale-cache"


@pytest.mark.parametrize("record", ["absent", "truncated", "garbage", "naive-time", "bad-digest", "a-folder"])
def test_a_damaged_replay_floor_record_fails_closed(tmp_path: Path, record: str) -> None:
    """A truncated or corrupt <channel>.newest.json read as no record, lowering the floor (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    old, old_sig = store.blobs[f"{BASE}/stable.json"], store.blobs[f"{BASE}/stable.json.sig"]
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    assert _read(store, tmp_path).catalog.blocklist
    path = tmp_path / "catalog" / "stable.newest.json"
    good = json.loads(path.read_text(encoding="utf-8"))
    damaged = {
        "truncated": b'{"generated_at": "2026-10-14',
        "garbage": b"\xff\xfe not json",
        "naive-time": json.dumps({**good, "generated_at": "2026-10-14T00:00:00"}).encode(),
        "bad-digest": json.dumps({**good, "sha256": "not-a-digest"}).encode(),
    }
    (tmp_path / "catalog" / "stable.cache.json").unlink()  # the newer index's cache is lost
    if record == "a-folder":
        path.unlink()
        path.mkdir()
    elif record in damaged:
        path.write_bytes(damaged[record])
    else:  # control: no record at all is the only state that reads as no floor
        path.unlink()
    store.blobs[f"{BASE}/stable.json"], store.blobs[f"{BASE}/stable.json.sig"] = old, old_sig
    read = _read(store, tmp_path)
    if record == "absent":
        assert read.fault is None and not read.catalog.blocklist
        return
    assert read.catalog is None and read.fault.code == "bad-cache", read.fault
    assert not (tmp_path / "catalog" / "stable.cache.json").exists()  # the replay was never cached


@pytest.mark.parametrize("record", ["file", "linked"])
def test_a_linked_replay_floor_record_never_lowers_the_floor(tmp_path: Path, record: str) -> None:
    """A link from <channel>.newest.json to an older record let a stale cache load again (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    assert _read(store, tmp_path).fault is None
    catalog_dir = tmp_path / "catalog"
    old_cache = (catalog_dir / "stable.cache.json").read_bytes()
    old_record = tmp_path / "old.newest.json"
    old_record.write_bytes((catalog_dir / "stable.newest.json").read_bytes())
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    assert _read(store, tmp_path).catalog.blocklist
    (catalog_dir / "stable.cache.json").write_bytes(old_cache)  # the newer index's cache write failed
    if record == "linked":
        (catalog_dir / "stable.newest.json").unlink()
        symlink_or_skip((catalog_dir / "stable.newest.json"), old_record)
    read = _read(store, tmp_path, refresh=False)
    assert read.catalog is None
    # control: the real record refuses the stale cache as stale-cache; a linked one is refused outright
    assert read.fault.code == ("stale-cache" if record == "file" else "unsafe-cache")
    if record == "linked":  # a refresh through the link is refused too, and caches nothing
        assert _read(store, tmp_path).fault.code == "unsafe-cache"
        assert (catalog_dir / "stable.cache.json").read_bytes() == old_cache


def test_control_a_newer_index_replaces_the_cache(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    assert _read(store, tmp_path).fault is None
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    read = _read(store, tmp_path)
    assert read.fault is None and read.catalog.blocklist
    # Re-serving the same generation is not a rollback either.
    assert _read(store, tmp_path).fault is None


@pytest.mark.parametrize("stamp", [None, "", "yesterday", "2026-10-13T00:00:00"])
def test_an_index_without_a_zoned_signing_time_is_refused(tmp_path: Path, stamp: str | None) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()], generated_at=stamp)  # type: ignore[arg-type]
    read = _read(store, tmp_path)
    assert read.catalog is None and read.fault.code == "bad-index" and "generated_at" in str(read.fault)


def test_overlapping_refreshes_cannot_write_an_older_index_last(tmp_path: Path) -> None:
    """Two refreshes could both pass the rollback check, then the older write last (Codex on PR #6522).

    Refresh A serves the older index and pauses between its check and its
    write (``now`` runs there); refresh B serves the newer, blocking index.
    Without the per-channel lock B finishes inside A's pause and A then
    overwrites it. With the lock B waits, A's pause times out, A writes, and B
    then replaces it, so the newer index is what boot reads.
    """
    store = LocalStore()
    old = store.publish("stable", [module_plugin()], generated_at="2026-10-13T00:00:00+00:00")
    old_blobs = {f"{BASE}/stable.json": old, f"{BASE}/stable.json.sig": store.blobs[f"{BASE}/stable.json.sig"]}
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at="2026-10-14T00:00:00+00:00")
    b_done = threading.Event()

    def a_pauses() -> float:
        b_done.wait(timeout=1.0)
        return 1.0

    def serve_old(url: str, *, max_bytes: int = 0) -> bytes:
        return old_blobs[url]

    def run_a() -> None:
        read_channel(
            "stable", CatalogCache(tmp_path), fetch=serve_old, base_url=BASE, trusted=store.trusted, now=a_pauses
        )

    a = threading.Thread(target=run_a)
    a.start()
    time.sleep(0.3)  # A is inside its pause
    assert _read(store, tmp_path, now=lambda: 2.0).catalog.blocklist
    b_done.set()
    a.join()
    assert _read(store, tmp_path, refresh=False).catalog.blocklist


def test_a_different_index_with_the_same_signing_time_cannot_replace_the_cache(tmp_path: Path) -> None:
    """Equal stamps were accepted whatever the content (Codex on PR #6522)."""
    store = LocalStore()
    same = "2026-10-14T00:00:00+00:00"
    block = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "vulnerable"}]
    store.publish("stable", [module_plugin()], block, generated_at=same)
    assert _read(store, tmp_path).catalog.blocklist
    store.publish("stable", [module_plugin()], generated_at=same)  # no block, same instant
    read = _read(store, tmp_path)
    assert read.fault.code == "rollback" and read.catalog.blocklist
    assert _read(store, tmp_path, refresh=False).catalog.blocklist
