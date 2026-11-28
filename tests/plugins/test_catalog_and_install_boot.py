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


@pytest.mark.parametrize("where", ["plugin-folder", "receipts", "none"])
def test_uninstall_clears_a_file_left_in_a_plugin_folders_place(tmp_path: Path, where: str) -> None:
    """Uninstall skipped a file at <plugins>/<id>, so every reinstall failed (Codex on PR #6522)."""
    from apps.plugins.installer import remove_installed, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    entry = read.catalog.entries[0]
    root = tmp_path / "plugins"
    root.mkdir()
    (root / "receipts").mkdir()
    corrupt = {"plugin-folder": root / "opendj.test-mod", "receipts": root / "receipts" / "opendj.test-mod"}
    if where in corrupt:
        corrupt[where].write_bytes(b"garbage")
    remove_installed(root, "opendj.test-mod")
    assert not any(p.exists() for p in corrupt.values())
    manifest = install_archive(root, store.blobs[entry.archive_url], entry)  # the reinstall now succeeds
    write_receipt(root, manifest, read.payload, read.signature)
    assert (root / "opendj.test-mod" / "1.0.0").is_dir()


def test_boot_clears_a_staging_folder_an_interrupted_install_left(tmp_path: Path) -> None:
    """A crash mid-copy left <id>-<uuid> in .staging for good, up to 512 MiB each (Codex on PR #6522)."""
    import uuid

    from apps.plugins.installer import STAGING_DIRNAME, recover_replacements

    staging = tmp_path / "plugins" / STAGING_DIRNAME
    cut_short = staging / f"opendj.test-mod-{uuid.uuid4().hex}"
    (cut_short / "python").mkdir(parents=True)
    (cut_short / "python" / "half.py").write_bytes(b"x" * 1024)
    foreign = [staging / "notes", staging / "opendj.test-mod-not-a-uuid"]  # control: not this installer's
    for folder in foreign:
        folder.mkdir()
    assert recover_replacements(tmp_path / "plugins", {}) == {}
    assert not cut_short.exists()
    assert all(folder.is_dir() for folder in foreign)


@pytest.mark.parametrize("staging_link", [True, False])
def test_boot_recovery_never_deletes_through_a_linked_staging_folder(tmp_path: Path, staging_link: bool) -> None:
    """A linked .staging let recovery rmtree a receipt-named folder outside the plugins dir (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, recover_replacements

    root = tmp_path / "plugins"
    root.mkdir()
    outside = tmp_path / "elsewhere"
    victim = outside / "@".join(["opendj.test-mod", "1.0.0.receipt-abc"])
    victim.mkdir(parents=True)
    (victim / "keep.txt").write_text("user data")
    if staging_link:
        symlink_or_skip((root / STAGING_DIRNAME), outside, target_is_directory=True)
        with pytest.raises(InstallError) as caught:
            recover_replacements(root, {})
        assert caught.value.code == "unsafe-path"
        assert (victim / "keep.txt").read_text() == "user data"
    else:  # control: a real staging folder's leftover receipt copy is still cleared
        leftover = root / STAGING_DIRNAME / victim.name
        leftover.mkdir(parents=True)
        recover_replacements(root, {})
        assert not leftover.exists()


def test_clearing_stray_files_never_touches_the_state_file(tmp_path: Path) -> None:
    """'state.json' is a valid plugin id, so a stray-file cleanup must still leave the state alone."""
    from apps.plugins.installer import remove_installed, sweep_unrecorded
    from apps.plugins.state import STATE_FILENAME

    root = tmp_path / "plugins"
    root.mkdir()
    (root / STATE_FILENAME).write_text("{}")
    sweep_unrecorded(root, {})
    remove_installed(root, STATE_FILENAME)
    assert (root / STATE_FILENAME).read_text() == "{}"


@pytest.mark.parametrize("hooked", ["none", "on_startup", "on_shutdown", "lifespan"])
def test_router_lifecycle_hooks_are_refused(tmp_path: Path, hooked: str) -> None:
    """The engine's own lifespan means FastAPI never runs a router's hooks (Codex on PR #6522)."""
    from contextlib import asynccontextmanager

    from fastapi import APIRouter

    from apps.plugins.host import PluginHost, PluginRegistrationError
    from apps.plugins.manifest import manifest_from_dict

    @asynccontextmanager
    async def lifespan(_app):  # type: ignore[no-untyped-def]
        yield

    kwargs = {
        "none": {},
        "on_startup": {"on_startup": [lambda: None]},
        "on_shutdown": {"on_shutdown": [lambda: None]},
        "lifespan": {"lifespan": lifespan},
    }[hooked]
    router = APIRouter(prefix="/plugtest", **kwargs)  # type: ignore[arg-type]
    router.add_api_route("/ping", lambda: {"pong": "x"})
    host = PluginHost(manifest=manifest_from_dict(module_plugin().manifest), data_dir=tmp_path)
    if hooked == "none":
        host.include_router(router)  # control: a plain router is accepted
        assert host.routers == [router]
        return
    with pytest.raises(PluginRegistrationError, match=r"host\.on_startup"):
        host.include_router(router)
    assert host.routers == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", "../old"),
        ("version", "1.0"),
        ("plugin_id", "../evil"),
        ("plugin_id", "state.json"),
    ],
)
def test_a_state_row_with_a_bad_id_or_version_stops_boot(tmp_path: Path, field: str, value: str) -> None:
    """A version like '../old' matched no folder, so boot cleanup deleted every real version (Codex on PR #6522)."""
    import json

    from apps.plugins.state import STATE_FILENAME, StateFileError, load_state

    row = {
        "plugin_id": "opendj.test-mod",
        "version": "1.0.0",
        "enabled": True,
        "source": "store:stable",
        "installed_at": "2026-10-13T00:00:00+00:00",
        "granted_permissions": [],
    }
    path = tmp_path / STATE_FILENAME
    path.write_text(json.dumps({"schema": 1, "plugins": {"opendj.test-mod": row}}))
    assert load_state(tmp_path).plugins["opendj.test-mod"].version == "1.0.0"  # control
    path.write_text(json.dumps({"schema": 1, "plugins": {"opendj.test-mod": {**row, field: value}}}))
    with pytest.raises(StateFileError, match=r"not semver|not a plugin id"):
        load_state(tmp_path)


@pytest.mark.parametrize("kind", ["api-route", "raw-route", "websocket", "mount"])
def test_only_guarded_http_routes_are_accepted(tmp_path: Path, kind: str) -> None:
    """A raw Route skipped the not-loaded guard and stayed live after a failed startup (Codex on PR #6522)."""
    from fastapi import APIRouter
    from starlette.responses import PlainTextResponse
    from starlette.staticfiles import StaticFiles

    from apps.plugins.host import PluginHost, PluginRegistrationError
    from apps.plugins.manifest import manifest_from_dict

    router = APIRouter(prefix="/plugtest")
    if kind == "api-route":
        router.add_api_route("/ping", lambda: {"pong": "x"})
    elif kind == "raw-route":
        router.add_route("/raw", lambda _request: PlainTextResponse("x"))
    elif kind == "websocket":
        router.add_websocket_route("/ws", lambda _ws: None)
    else:
        (tmp_path / "static").mkdir()
        router.mount("/plugtest/files", StaticFiles(directory=tmp_path / "static"))
    host = PluginHost(manifest=manifest_from_dict(module_plugin().manifest), data_dir=tmp_path)
    if kind == "api-route":
        host.include_router(router)  # control: an ordinary FastAPI route is accepted
        assert host.routers == [router]
        return
    with pytest.raises(PluginRegistrationError, match="only FastAPI HTTP routes"):
        host.include_router(router)
    assert host.routers == []


@pytest.mark.parametrize("version", ["1.0.0", "..", ".", "1.0"])
def test_boot_recovery_ignores_markers_whose_version_is_not_semver(tmp_path: Path, version: str) -> None:
    """'opendj.test-mod@...previous' parsed as version '..', and rollback deleted the whole plugins folder (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, recover_replacements
    from apps.plugins.state import STATE_FILENAME

    root = tmp_path / "plugins"
    (root / "opendj.other-mod" / "2.0.0").mkdir(parents=True)
    (root / "opendj.other-mod" / "2.0.0" / "keep.txt").write_text("installed")
    (root / STATE_FILENAME).write_text("{}")
    marker = root / STAGING_DIRNAME / "@".join(["opendj.test-mod", f"{version}.previous"])
    (marker / "old").mkdir(parents=True)
    recover_replacements(root, {})
    assert (root / STATE_FILENAME).read_text() == "{}"
    assert (root / "opendj.other-mod" / "2.0.0" / "keep.txt").read_text() == "installed"
    if version == "1.0.0":  # control: a real marker is still rolled back into place
        assert (root / "opendj.test-mod" / "1.0.0" / "old").is_dir()
        assert not marker.exists()
    else:
        assert marker.is_dir()  # left alone: not something this installer wrote


@pytest.mark.parametrize("link", ["none", "folder", "file"])
def test_a_refresh_never_writes_the_cache_through_a_link(tmp_path: Path, link: str) -> None:
    """A linked <plugins>/catalog let a refresh overwrite a file outside the plugins folder (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    root = tmp_path / "plugins"
    root.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "stable.cache.json").write_text("user data")
    if link == "folder":
        symlink_or_skip((root / "catalog"), outside, target_is_directory=True)
    elif link == "file":
        (root / "catalog").mkdir()
        symlink_or_skip((root / "catalog" / "stable.cache.json"), outside / "stable.cache.json")
    read = _read(store, root, refresh=True)
    assert (outside / "stable.cache.json").read_text() == "user data"
    if link == "none":  # control: a real folder is written as before
        assert read.fault is None and read.catalog is not None
        assert (root / "catalog" / "stable.cache.json").is_file()
    else:
        assert read.fault is not None and read.fault.code == "unsafe-cache"


def test_a_linked_version_folder_is_refused_before_anything_is_deleted(tmp_path: Path) -> None:
    """Boot verification never follows a planted version-folder link (Codex on PR #6522)."""
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    root = tmp_path / "plugins"
    entry = _entry(store, root)
    manifest = install_archive(root, store.blobs[entry.archive_url], entry)
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))  # control
    base = install_dir(root, manifest.plugin_id, manifest.version)
    outside = tmp_path / "outside"
    shutil.copytree(base, outside)
    (outside / "__pycache__").mkdir()
    shutil.rmtree(base)
    symlink_or_skip(base, outside, target_is_directory=True)
    for check in (
        lambda: verify_installed(root, manifest),
        lambda: read_installed_manifest(root, "opendj.test-mod", "1.0.0"),
    ):
        with pytest.raises(InstallError) as caught:
            check()
        assert caught.value.code == "unsafe-path"
    assert (outside / "__pycache__").is_dir()


@pytest.mark.parametrize("break_it", [False, True])
def test_a_cache_that_cannot_be_written_is_a_channel_fault(tmp_path: Path, break_it: bool) -> None:
    """A file where the cache folder goes made a refresh raise a 500 (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    cache = CatalogCache(tmp_path / "plugins")
    if break_it:
        cache.root.parent.mkdir(parents=True)
        cache.root.write_bytes(b"not a folder")
    read = read_channel("stable", cache, fetch=store.fetch, base_url=BASE, refresh=True, trusted=store.trusted)
    if not break_it:  # control
        assert read.fault is None and read.catalog is not None
        return
    assert read.fault is not None and read.fault.code == "cache-write-failed"


@pytest.mark.parametrize("linked", [False, True])
def test_a_linked_plugins_folder_is_refused(tmp_path: Path, linked: bool) -> None:
    """Every path below a linked root resolved beneath its target and passed (Codex on PR #6522)."""
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    outside = tmp_path / "outside"
    outside.mkdir()
    if linked:
        symlink_or_skip(root, outside, target_is_directory=True)
    else:  # control
        root.mkdir()
    if not linked:
        install_archive(root, store.blobs[entry.archive_url], entry)
        return
    with pytest.raises(InstallError) as caught:
        install_archive(root, store.blobs[entry.archive_url], entry)
    assert caught.value.code == "unsafe-path"
    assert list(outside.iterdir()) == []


@pytest.mark.parametrize("linked", [False, True])
def test_a_linked_plugins_folder_stops_state_and_catalog_writes(tmp_path: Path, linked: bool) -> None:
    """Boot logged the installer's refusal and kept writing state and catalogs through the link (Codex on PR #6522)."""
    from apps.plugins.state import PluginState, StateFileError, load_state, save_state

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    root = tmp_path / "plugins"
    outside = tmp_path / "outside"
    outside.mkdir()
    if linked:
        symlink_or_skip(root, outside, target_is_directory=True)
    if not linked:  # control
        save_state(root, PluginState(labs_opt_in=True))
        assert load_state(root).labs_opt_in
        assert (
            read_channel("stable", CatalogCache(root), fetch=store.fetch, base_url=BASE, trusted=store.trusted).fault
            is None
        )
        return
    for touch in (lambda: load_state(root), lambda: save_state(root, PluginState(labs_opt_in=True))):
        with pytest.raises(StateFileError, match="symlink"):
            touch()
    read = read_channel("stable", CatalogCache(root), fetch=store.fetch, base_url=BASE, trusted=store.trusted)
    assert read.fault is not None and read.fault.code == "unsafe-cache"
    assert list(outside.iterdir()) == []


_STATE_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.state import PluginState, StateFileError, load_state, save_state
root, limit = Path(sys.argv[1]), int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails


def attempt(step):
    try:
        step()
    except StateFileError as exc:
        print("refused" if "larger than" in str(exc) else exc)


attempt(lambda: print(load_state(root).labs_opt_in))
attempt(lambda: save_state(root, PluginState()))  # refused over a file that does not load, never overwritten
attempt(lambda: print(load_state(root).labs_opt_in))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("state", ["real", "huge"])
def test_an_oversized_state_file_is_refused_without_reading_it_whole(tmp_path: Path, state: str) -> None:
    """A huge (here sparse) state.json was read whole at every boot and on every save (Codex on PR #6522),
    and a save over it was written as if the file were empty (Sol on PR #6522)."""
    import subprocess

    from apps.plugins.state import STATE_FILENAME, PluginState, save_state

    root = tmp_path / "plugins"
    save_state(root, PluginState(labs_opt_in=True))
    limit = 1 << 29
    if state == "huge":
        with (root / STATE_FILENAME).open("r+b") as handle:
            handle.truncate(limit + (limit >> 2))  # past the address-space limit; sparse, so no disk is used
    result = subprocess.run(
        [sys.executable, "-c", _STATE_CAPPED, str(root), str(limit)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    expected = ["True", "False"] if state == "real" else ["refused", "refused", "refused"]  # "real" is the control
    assert (result.returncode, result.stdout.split()) == (0, expected), result.stderr
