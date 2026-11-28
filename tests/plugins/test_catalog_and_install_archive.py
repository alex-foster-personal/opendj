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


def test_the_publisher_refuses_an_archive_past_the_client_download_limit(tmp_path: Path) -> None:
    """An archive over the download cap was signed though every client refuses it as too large (Codex on PR #6522)."""
    import inspect

    from apps.plugins.installer import MAX_ARCHIVE_BYTES, check_archive

    archive = module_plugin().archive()
    with pytest.raises(InstallError) as caught:
        check_archive(archive, max_bytes=len(archive) - 1)
    assert caught.value.code == "too-large"
    assert check_archive(archive, max_bytes=len(archive)).plugin_id == "opendj.test-mod"  # control: at the cap
    # The publisher's default is the same constant the install route downloads with.
    assert inspect.signature(check_archive).parameters["max_bytes"].default == MAX_ARCHIVE_BYTES


def _entry_for(archive: bytes, entry):
    import hashlib
    from dataclasses import replace

    return replace(entry, archive_sha256=hashlib.sha256(archive).hexdigest(), archive_size=len(archive))


def test_an_unlisted_file_is_refused_even_with_a_matching_hash(tmp_path: Path) -> None:
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    archive = plugin.archive(extra={"ui/planted.js": b"steal()"})
    with pytest.raises(InstallError) as exc:
        install_archive(tmp_path, archive, _entry_for(archive, entry))
    assert exc.value.code == "unlisted-file"


def test_zip_slip_and_symlinks_are_refused(tmp_path: Path) -> None:
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    slip = plugin.archive(extra={"../../evil.py": b"x"})
    with pytest.raises(InstallError, match="escapes"):
        install_archive(tmp_path, slip, _entry_for(slip, entry))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("opendj-plugin.json", plugin.manifest_bytes)
        info = zipfile.ZipInfo("ui/index.js")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(info, "/etc/passwd")
    link = buf.getvalue()
    with pytest.raises(InstallError, match="symlink"):
        install_archive(tmp_path, link, _entry_for(link, entry))


@pytest.mark.parametrize("path", ["C:evil.py", "C:/evil.py", "ui/C:evil.js"])
def test_a_windows_drive_path_is_refused(path: str) -> None:
    """Path(staging) / "C:/x" leaves staging on Windows (Sentry on PR #6522)."""
    assert check_archive_path("ui/index.js") == "ui/index.js"  # control
    with pytest.raises(ManifestError, match="not a plain relative path"):
        check_archive_path(path)


def test_an_endless_body_is_refused_at_the_cap_not_buffered() -> None:
    """The host is untrusted until the signature checks (Sentry on PR #6522)."""
    import itertools

    assert read_bounded([b"ab", b"cd"], "u", 4) == b"abcd"  # control: exactly the cap
    with pytest.raises(CatalogFetchError, match="larger than 4096"):
        read_bounded(itertools.repeat(b"x" * 1024), "u", 4096)


def test_a_file_changed_after_install_fails_verification(tmp_path: Path) -> None:
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    manifest = install_archive(tmp_path, store.blobs[entry.archive_url], entry)
    target = install_dir(tmp_path, manifest.plugin_id, manifest.version) / "python/apps/plugtest_mod/plugin.py"
    target.write_text("import os; os.system('x')\n")
    with pytest.raises(InstallError) as exc:
        verify_installed(tmp_path, manifest)
    assert exc.value.code == "tampered"


@pytest.mark.timeout(30)  # hashing the sparse file whole would run for minutes
@pytest.mark.parametrize("size", ["same", "huge"])
def test_an_installed_file_grown_past_the_unpacked_cap_is_refused_unread(tmp_path: Path, size: str) -> None:
    """Boot hashed an installed file to EOF however large it had grown, stalling startup (Codex on PR #6522)."""
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    manifest = install_archive(tmp_path, store.blobs[entry.archive_url], entry)
    target = install_dir(tmp_path, manifest.plugin_id, manifest.version) / "python/apps/plugtest_mod/plugin.py"
    if size == "same":  # control: an untouched install still verifies
        verify_installed(tmp_path, manifest)
        return
    with target.open("r+b") as handle:
        handle.truncate(64 * 1024**3)  # a sparse file far past the cap: hashing it whole would take minutes
    with pytest.raises(InstallError) as exc:
        verify_installed(tmp_path, manifest)
    assert exc.value.code == "tampered" and "larger than" in str(exc.value)


def test_sideload_needs_developer_mode(tmp_path: Path) -> None:
    src = module_plugin().write_dir(tmp_path / "src")
    with pytest.raises(InstallError) as exc:
        install_directory(tmp_path / "plugins", src, environ={})
    assert exc.value.code == "dev-mode-off"
    manifest = install_directory(tmp_path / "plugins", src, environ={"MDT_PLUGIN_DEV": "1"})
    verify_installed(tmp_path / "plugins", manifest)
