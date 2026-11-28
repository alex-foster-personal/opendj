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


def test_a_fetch_fault_over_a_damaged_cache_reports_the_cache(tmp_path: Path) -> None:
    """Offline over a damaged cache names the cache: reconnecting cannot repair it (Sol on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    assert _read(store, tmp_path).fault is None
    (tmp_path / "catalog" / "stable.cache.json").write_text("{not json", encoding="utf-8")

    def offline(url: str, **_: object) -> bytes:
        raise CatalogFetchError("unreachable", f"{url} is offline")

    read = read_channel("stable", CatalogCache(tmp_path), fetch=offline, base_url=BASE, trusted=store.trusted)
    assert read.catalog is None and read.fault is not None and read.fault.code == "bad-cache", read.fault


@pytest.mark.parametrize("stamp", ["1e309", "-1e309", "NaN", "1e308", "-1e308", "1700000000.5"])
def test_a_cache_stamp_that_is_not_finite_is_a_named_fault(tmp_path: Path, stamp: str) -> None:
    """An infinite fetched_at with a valid signed payload made the plugins page 500 (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    assert _read(store, tmp_path).fault is None
    path = tmp_path / "catalog" / "stable.cache.json"
    body = path.read_text()
    head, _, tail = body.partition('"fetched_at": ')
    path.write_text(head + '"fetched_at": ' + stamp + tail[tail.index(",") :])
    read = _read(store, tmp_path, refresh=False)
    if stamp == "1700000000.5":  # control: a finite stamp still reads
        assert read.fault is None and read.catalog is not None
        return
    assert read.catalog is None and read.fault is not None and read.fault.code == "bad-cache"


@pytest.mark.parametrize("where", ["none", "plugins", "receipts"])
def test_the_boot_sweep_clears_a_stray_file_named_like_a_plugin(tmp_path: Path, where: str) -> None:
    """A file named like a plugin id blocked every later install of it, with no Uninstall to clear it (Codex on PR #6522)."""
    from apps.plugins.installer import RECEIPTS_DIRNAME, sweep_unrecorded

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    (root / RECEIPTS_DIRNAME).mkdir(parents=True)
    stray = {"plugins": root / "opendj.test-mod", "receipts": root / RECEIPTS_DIRNAME / "opendj.test-mod"}.get(where)
    if stray is not None:
        stray.write_bytes(b"left over")
    sweep_unrecorded(root, {})
    assert not (stray is not None and stray.exists())
    install_archive(root, store.blobs[entry.archive_url], entry)  # control and fix: the install now lands


@pytest.mark.parametrize("linked", [False, True])
def test_a_sideload_refuses_files_under_a_linked_folder(tmp_path: Path, linked: bool) -> None:
    """A linked parent folder copied outside bytes into the install (Codex on PR #6522)."""
    src = module_plugin().write_dir(tmp_path / "src")
    if linked:
        outside = tmp_path / "outside"
        shutil.move(str(src / "python"), outside)
        symlink_or_skip((src / "python"), outside, target_is_directory=True)
    root = tmp_path / "plugins"
    if not linked:  # control
        install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})
        return
    with pytest.raises(InstallError) as caught:
        install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})
    assert caught.value.code == "unsafe-path"
    assert not (root / "opendj.test-mod").exists()


def test_a_plugins_path_that_is_a_file_stops_state(tmp_path: Path) -> None:
    """A regular file at the plugins root read as empty state, then every write raised FileExistsError (Codex on PR #6522)."""
    from apps.plugins.state import PluginState, StateFileError, load_state, save_state

    folder = tmp_path / "ok" / "plugins"
    save_state(folder, PluginState(labs_opt_in=True))  # control: a real folder loads
    assert load_state(folder).labs_opt_in
    assert load_state(tmp_path / "absent" / "plugins") == PluginState()  # control: a missing folder is empty state
    root = tmp_path / "plugins"
    root.write_bytes(b"not a folder")
    for touch in (lambda: load_state(root), lambda: save_state(root, PluginState(labs_opt_in=True))):
        with pytest.raises(StateFileError, match="not a folder"):
            touch()
    assert root.read_bytes() == b"not a folder"


@pytest.mark.parametrize("change", ["none", "raw-route", "outside-prefix", "on_startup"])
def test_a_router_changed_after_include_is_checked_again_before_mount(tmp_path: Path, change: str) -> None:
    """include_router checked a router once; register could then add a raw route that skipped the guard (Codex on PR #6522)."""
    from fastapi import APIRouter
    from starlette.responses import PlainTextResponse

    from apps.plugins.host import PluginHost, PluginRegistrationError
    from apps.plugins.manifest import manifest_from_dict

    router = APIRouter()
    router.add_api_route("/plugtest/ping", lambda: {"pong": "x"})
    host = PluginHost(manifest=manifest_from_dict(module_plugin().manifest), data_dir=tmp_path)
    host.include_router(router)
    if change == "none":  # control: an unchanged router seals, and later changes miss the mounted copy
        host.seal_routers()
        router.add_route("/plugtest/late", lambda _request: PlainTextResponse("x"))
        assert [r.path for r in host.routers[0].routes] == ["/plugtest/ping"]
        return
    if change == "raw-route":
        router.add_route("/plugtest/raw", lambda _request: PlainTextResponse("x"))
    elif change == "outside-prefix":
        router.add_api_route("/elsewhere", lambda: {"x": 1})
    else:
        router.on_startup.append(lambda: None)
    with pytest.raises(
        PluginRegistrationError, match=r"only FastAPI HTTP routes|outside its declared|host\.on_startup"
    ):
        host.seal_routers()


def test_a_file_in_the_receipt_folders_place_neither_blocks_an_install_nor_strands_a_rollback(tmp_path: Path) -> None:
    """Restoring the old receipt under a plain file raised and left the old build stranded in staging (Codex on PR #6522)."""
    import shutil

    from apps.plugins.installer import (
        RECEIPTS_DIRNAME,
        STAGING_DIRNAME,
        read_installed_manifest,
        receipt_written,
        recover_replacements,
        verify_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    entry = read.catalog.entries[0]
    root = tmp_path / "plugins"
    receipts = root / RECEIPTS_DIRNAME / "opendj.test-mod"
    receipts.parent.mkdir(parents=True)
    receipts.write_bytes(b"not a folder")
    with receipt_written(root, entry.manifest, read.payload, read.signature):  # a stray file no longer fails it
        install_archive(root, store.blobs[entry.archive_url], entry)
    old = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    verify_receipt(root, old, "stable", trusted=store.trusted)  # control: installed and signed
    # A replacement cut short: old files and old receipt aside, new files in place, receipt folder a file.
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    aside = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0"))
    shutil.copytree(receipts, Path(f"{aside}.receipt"))
    final.rename(Path(f"{aside}.previous"))
    final.mkdir()
    (final / "half-written.txt").write_text("new")
    shutil.rmtree(receipts)
    receipts.write_bytes(b"not a folder")
    recover_replacements(root, {})  # what boot does
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("linked", ["none", "source", "manifest"])
def test_a_sideload_refuses_a_linked_source_folder_or_manifest(tmp_path: Path, linked: str) -> None:
    """The source folder itself was never checked, so a linked one copied every file from its target (Codex on PR #6522)."""
    from apps.plugins.installer import MANIFEST_FILENAME, preview_directory

    real = module_plugin().write_dir(tmp_path / "real")
    src = real
    if linked == "source":
        src = tmp_path / "src"
        symlink_or_skip(src, real, target_is_directory=True)
    elif linked == "manifest":
        shutil.move(str(real / MANIFEST_FILENAME), tmp_path / "manifest.json")
        symlink_or_skip((real / MANIFEST_FILENAME), tmp_path / "manifest.json")
    root = tmp_path / "plugins"
    env = {"MDT_PLUGIN_DEV": "1"}
    if linked == "none":  # control
        preview_directory(src, environ=env)
        install_directory(root, src, environ=env)
        return
    for attempt in (lambda: preview_directory(src, environ=env), lambda: install_directory(root, src, environ=env)):
        with pytest.raises(InstallError) as caught:
            attempt()
        assert caught.value.code == "unsafe-path"
    assert not (root / "opendj.test-mod").exists()


@pytest.mark.parametrize("leftover", ["none", "file"])
def test_a_stale_receipt_backup_is_cleared_before_a_replacement_so_rollback_keeps_the_right_receipt(
    tmp_path: Path, leftover: str
) -> None:
    """A backup an earlier commit could not remove was taken as the new one's; rollback restored nothing (Codex on PR #6522)."""
    from apps.plugins.installer import (
        STAGING_DIRNAME,
        read_installed_manifest,
        receipt_written,
        verify_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    old_entry = old.catalog.entries[0]
    root = tmp_path / "plugins"
    with receipt_written(root, old_entry.manifest, old.payload, old.signature):
        install_archive(root, store.blobs[old_entry.archive_url], old_entry)
    store.publish("stable", [module_plugin(route="/pong")])
    new = _read(store, tmp_path / "cat2")
    new_entry = new.catalog.entries[0]
    backup = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0.receipt"))
    if leftover == "file":
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(b"left by an earlier commit")

    def then() -> None:
        with receipt_written(root, new_entry.manifest, new.payload, new.signature):
            raise RuntimeError("state write failed")

    with pytest.raises(RuntimeError):
        install_archive(root, store.blobs[new_entry.archive_url], new_entry, then=then)
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    assert landed.to_wire() == old_entry.manifest.to_wire()
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)  # the old build and its own receipt
    assert not backup.exists()


@pytest.mark.parametrize("shape", ["none", "index", "sig"])
def test_a_folder_in_a_receipt_files_place_does_not_strand_a_rollback(tmp_path: Path, shape: str) -> None:
    """unlink() on a folder-shaped receipt path raised before the old files went back (Codex on PR #6522)."""
    import shutil

    from apps.plugins.installer import (
        RECEIPTS_DIRNAME,
        STAGING_DIRNAME,
        read_installed_manifest,
        receipt_written,
        recover_replacements,
        verify_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    entry = read.catalog.entries[0]
    root = tmp_path / "plugins"
    with receipt_written(root, entry.manifest, read.payload, read.signature):
        install_archive(root, store.blobs[entry.archive_url], entry)
    receipts = root / RECEIPTS_DIRNAME / "opendj.test-mod"
    # A replacement cut short: old files and old receipt aside, new files in place.
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    aside = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0"))
    shutil.copytree(receipts, Path(f"{aside}.receipt"))
    final.rename(Path(f"{aside}.previous"))
    final.mkdir()
    (final / "half-written.txt").write_text("new")
    if shape != "none":  # control "none": the receipt files are still plain files
        name = "1.0.0.index.json" + (".sig" if shape == "sig" else "")
        (receipts / name).unlink()
        (receipts / name / "stray").mkdir(parents=True)
    recover_replacements(root, {})  # what boot does
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("marker", ["file", "folder"])
def test_a_marker_that_cannot_be_removed_after_commit_does_not_fail_the_install(tmp_path: Path, marker: str) -> None:
    """Removing .txn after the commit point raised, so a landed install was reported as failed (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    archive = store.blobs[entry.archive_url]
    install_archive(root, archive, entry)
    txn = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0.txn"))

    def then() -> None:
        if marker == "folder":  # control "file": the marker stays a plain file and is removed
            txn.unlink()
            (txn / "held").mkdir(parents=True)  # unlink() of a non-empty folder fails on every platform

    install_archive(root, archive, entry, then=then, install_id="new-install")
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))
    assert txn.exists() == (marker == "folder")  # left for the next replacement to clear
    install_archive(root, archive, entry)  # which it does, before starting
    assert not txn.exists()


@pytest.mark.parametrize("shape", ["file", "folder"])
def test_a_folder_shaped_receipt_does_not_block_uninstall_or_the_boot_sweep(tmp_path: Path, shape: str) -> None:
    """unlink() on a folder at a receipt path failed every uninstall retry (Codex on PR #6522)."""
    from apps.plugins.installer import RECEIPTS_DIRNAME, remove_installed, sweep_unrecorded

    for sweep in (False, True):
        root = tmp_path / f"plugins-{sweep}"
        (root / "opendj.test-mod" / "1.0.0").mkdir(parents=True)
        receipts = root / RECEIPTS_DIRNAME / "opendj.test-mod"
        receipts.mkdir(parents=True)
        index = receipts / "1.0.0.index.json"
        if shape == "folder":
            (index / "stray").mkdir(parents=True)
        else:  # control: a plain receipt file
            index.write_text("{}")
        (receipts / "1.0.0.index.json.sig").write_bytes(b"sig")
        if sweep:
            sweep_unrecorded(root, {})
        else:
            remove_installed(root, "opendj.test-mod")
        assert not (root / "opendj.test-mod").exists()
        assert not receipts.exists()


@pytest.mark.parametrize("link", ["none", "file", "folder"])
def test_a_linked_cache_never_restores_an_older_catalog(tmp_path: Path, link: str) -> None:
    """A cache file swapped for a link to an older signed cache undid a blocklist entry at boot (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    root = tmp_path / "plugins"
    root.mkdir()
    assert _read(store, root, refresh=True).catalog.blocklist == ()
    older = tmp_path / "older"
    older.mkdir()
    (older / "stable.cache.json").write_bytes((root / "catalog" / "stable.cache.json").read_bytes())
    store.publish(
        "stable",
        [module_plugin()],
        blocklist=[{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}],
    )
    assert _read(store, root, refresh=True).catalog.blocklist != ()
    if link == "file":
        (root / "catalog" / "stable.cache.json").unlink()
        symlink_or_skip((root / "catalog" / "stable.cache.json"), older / "stable.cache.json")
    elif link == "folder":
        shutil.rmtree(root / "catalog")
        symlink_or_skip((root / "catalog"), older, target_is_directory=True)
    boot = read_channel("stable", CatalogCache(root), refresh=False, trusted=store.trusted)
    refreshed = _read(store, root, refresh=True)
    if link == "none":  # control: the real cache still serves the newer catalog and its blocklist
        assert boot.fault is None and boot.catalog is not None and boot.catalog.blocklist != ()
        return
    for read in (boot, refreshed):
        assert read.catalog is None
        assert read.fault is not None and read.fault.code == "unsafe-cache"


@pytest.mark.parametrize("shape", ["folder", "file"])
def test_a_file_in_a_versions_place_does_not_strand_a_failed_repair(tmp_path: Path, shape: str) -> None:
    """Rollback listed a file-shaped old version as a folder and stranded every later install (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    entry = _entry(store, tmp_path)
    archive = store.blobs[entry.archive_url]
    root = tmp_path / "plugins"
    install_archive(root, archive, entry)
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    if shape == "file":
        shutil.rmtree(final)
        final.write_text("stray")

    def fails() -> None:
        raise OSError("a later write failed")

    with pytest.raises(OSError, match="a later write failed"):
        install_archive(root, archive, entry, then=fails)
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []
    if shape == "folder":  # control: a real old copy still goes back
        verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))
    install_archive(root, archive, entry)  # a later repair lands
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))


@pytest.mark.parametrize("shape", ["folder", "file"])
@pytest.mark.parametrize("fails", [False, True])
def test_a_file_in_the_receipts_folders_place_does_not_strand_an_install(
    tmp_path: Path, shape: str, fails: bool
) -> None:
    """A file at <plugins>/receipts failed the receipt write, then the rollback, stranding the plugin (Codex on PR #6522)."""
    from apps.plugins.installer import (
        RECEIPTS_DIRNAME,
        STAGING_DIRNAME,
        read_installed_manifest,
        receipt_written,
        verify_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    entry = read.catalog.entries[0]
    archive = store.blobs[entry.archive_url]
    root = tmp_path / "plugins"
    with receipt_written(root, entry.manifest, read.payload, read.signature):
        install_archive(root, archive, entry)
    if shape == "file":  # control "folder": the receipts folder is intact
        shutil.rmtree(root / RECEIPTS_DIRNAME)
        (root / RECEIPTS_DIRNAME).write_text("stray")

    def records(fail: bool) -> None:
        with receipt_written(root, entry.manifest, read.payload, read.signature):
            if fail:
                raise OSError("a later write failed")

    if fails:
        with pytest.raises(OSError, match="a later write failed"):
            install_archive(root, archive, entry, then=lambda: records(True))
        assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []
        verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))  # the old copy is back
    install_archive(root, archive, entry, then=lambda: records(False))  # a repair lands with its receipt
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)


@pytest.mark.parametrize("marker", ["none", "file"])
def test_a_file_shaped_previous_marker_does_not_block_a_replacement(tmp_path: Path, marker: str) -> None:
    """A regular file at <id>@<version>.previous made every replacement of that version fail (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    entry = _entry(store, tmp_path)
    archive = store.blobs[entry.archive_url]
    root = tmp_path / "plugins"
    install_archive(root, archive, entry)
    if marker == "file":  # control "none": no marker at all
        (root / STAGING_DIRNAME).mkdir(exist_ok=True)
        (root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0.previous"))).write_text("stray")
    install_archive(root, archive, entry)
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


def test_a_save_from_older_state_never_drops_a_verified_channel(tmp_path: Path) -> None:
    """A route saving state it loaded before a channel was noted would erase that channel's requirement."""
    from apps.plugins.state import PluginState, load_state, save_state

    root = tmp_path / "plugins"
    save_state(root, PluginState(blocklist_channels=frozenset({"stable", "labs"})))
    save_state(root, PluginState(labs_opt_in=True))  # loaded earlier, saved later
    assert load_state(root) == PluginState(labs_opt_in=True, blocklist_channels=frozenset({"stable", "labs"}))


_PIPE_READERS = ["none", "manifest", "payload", "receipt", "state", "catalog-cache", "catalog-floor"]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="os.mkfifo is POSIX-only; Windows has no FIFO to swap in")
@pytest.mark.timeout(30)
@pytest.mark.parametrize("swap", _PIPE_READERS)
def test_a_plugin_file_swapped_for_a_pipe_is_refused_without_blocking(tmp_path: Path, swap: str) -> None:
    """A FIFO in an installed manifest's place hung boot in open() before any check ran (Codex on PR #6522)."""
    from apps.plugins.installer import write_receipt
    from apps.plugins.state import STATE_FILENAME, StateFileError, load_state

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    cache = CatalogCache(tmp_path / "cat")
    entry = read.catalog.entries[0]
    root = tmp_path / "plugins"
    installed = install_archive(root, store.blobs[entry.archive_url], entry)
    write_receipt(root, installed, read.payload, read.signature)
    (root / STATE_FILENAME).write_text(json.dumps({"schema": 1, "plugins": {}}))
    base = install_dir(root, installed.plugin_id, installed.version)
    target = {
        "manifest": base / "opendj-plugin.json",
        "payload": base / sorted(installed.files)[0],
        "receipt": root / "receipts" / installed.plugin_id / f"{installed.version}.index.json",
        "state": root / STATE_FILENAME,
        "catalog-cache": cache._unlinked("stable"),
        "catalog-floor": cache._newest_path("stable"),
    }.get(swap)
    if target is not None:
        assert target.is_file()  # the swap replaces a file each reader really reads
        target.unlink()
        os.mkfifo(target)
    readers = {
        "manifest": lambda: read_installed_manifest(root, installed.plugin_id, installed.version),
        "payload": lambda: verify_installed(root, installed),
        "receipt": lambda: verify_receipt(root, installed, "stable", trusted=store.trusted),
        "state": lambda: load_state(root),
        "catalog-cache": lambda: cache.load("stable"),
        "catalog-floor": lambda: cache.newest("stable"),
    }
    if swap == "none":  # control: every reader succeeds on the regular files
        for reader in readers.values():
            reader()
        return
    errors = {"state": StateFileError, "catalog-cache": CatalogError, "catalog-floor": CatalogError}
    with pytest.raises(errors.get(swap, InstallError)) as caught:
        readers[swap]()
    if isinstance(caught.value, InstallError):
        assert caught.value.code == "tampered"  # the payload check refuses a FIFO before it hashes
    else:
        assert "not a regular file" in str(caught.value)


@pytest.mark.parametrize("swap", ["none", "link"])
def test_a_plugin_folder_swapped_for_a_link_is_never_cleared_through_it(tmp_path: Path, swap: str) -> None:
    """Uninstall walked a folder renamed and replaced by a link after its checks (Codex on PR #6522)."""
    from apps.plugins.installer import _CLEAR_BY_DESCRIPTOR, _clear_folder

    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("user data")
    (outside / "nested").mkdir()
    (outside / "nested" / "deep.txt").write_text("user data")
    folder = tmp_path / "plugins" / "opendj.test-mod"
    if swap == "none":  # control: a real folder is cleared except what keep claims
        (folder / "1.0.0").mkdir(parents=True)
        (folder / "1.0.0" / "f.py").write_text("x")
        (folder / "2.0.0").mkdir()
        _clear_folder(folder, lambda name: name == "2.0.0")
        assert sorted(p.name for p in folder.iterdir()) == ["2.0.0"]
        _clear_folder(folder, lambda name: False)
        assert not folder.exists()
    else:  # the state the race leaves: the validated name now is a link to an outside folder
        folder.parent.mkdir(parents=True)
        symlink_or_skip(folder, outside, target_is_directory=True)
        if _CLEAR_BY_DESCRIPTOR:
            with pytest.raises(InstallError) as caught:
                _clear_folder(folder, lambda name: False)
            assert caught.value.code == "unsafe-path"
        else:  # by path: a link is left alone rather than walked
            _clear_folder(folder, lambda name: False)
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt", "nested"]
    assert (outside / "nested" / "deep.txt").read_text() == "user data"
