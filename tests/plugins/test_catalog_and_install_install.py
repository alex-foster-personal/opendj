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
    _LOAD_CAPPED,
    _PIPE_READERS,
    _STATE_CAPPED,
    _VERIFY_CAPPED,
    _entry,
    _entry_for,
    _read,
)


@pytest.mark.parametrize("link", ["none", "plugin-folder", "receipts", "staging"])
def test_the_installer_never_writes_or_deletes_through_a_symlink(tmp_path: Path, link: str) -> None:
    """A planted link at <plugins>/<id> turned an install into rmtree of outside data (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, remove_installed, write_receipt

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    read = _read(store, tmp_path / "cat")
    entry = read.catalog.entries[0]
    root = tmp_path / "plugins"
    root.mkdir()
    outside = tmp_path / "precious"
    (outside / "1.0.0").mkdir(parents=True)
    (outside / "1.0.0" / "keep.txt").write_text("user data")
    target = {
        "plugin-folder": root / "opendj.test-mod",
        "receipts": root / "receipts" / "opendj.test-mod",
        "staging": root / STAGING_DIRNAME,
    }.get(link)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        symlink_or_skip(target, outside, target_is_directory=True)

    def install() -> None:
        manifest = install_archive(root, store.blobs[entry.archive_url], entry)
        write_receipt(root, manifest, read.payload, read.signature)

    if link == "none":
        install()  # control
        remove_installed(root, "opendj.test-mod")
        assert not (root / "opendj.test-mod").exists()
    else:
        with pytest.raises(InstallError) as caught:
            install()
        assert caught.value.code == "unsafe-path"
        if link != "staging":
            with pytest.raises(InstallError):
                remove_installed(root, "opendj.test-mod")
    assert (outside / "1.0.0" / "keep.txt").read_text() == "user data"
    assert sorted(p.name for p in outside.iterdir()) == ["1.0.0"]


def test_a_same_version_reinstall_keeps_the_old_copy_until_the_new_one_lands(tmp_path: Path) -> None:
    """The old copy was deleted before the new one was renamed in (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest, recover_replacements

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    archive = store.blobs[entry.archive_url]
    install_archive(root, archive, entry)
    install_archive(root, archive, entry)  # replaced in place
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []  # nothing left aside
    # A crash between the two renames leaves the old copy aside and no version folder.
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    aside = root / STAGING_DIRNAME / f"{final.parent.name}@{final.name}.previous"
    final.rename(aside)
    with pytest.raises(InstallError) as caught:  # never stack a new replacement on an unrecovered one
        install_archive(root, archive, entry)
    assert caught.value.code == "recovery-pending"
    recover_replacements(root, {})  # at the next boot, puts it back
    manifest = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    assert final.is_dir() and not aside.exists()
    verify_installed(root, manifest)


@pytest.mark.parametrize("change", ["none", "swapped"])
def test_the_python_snapshot_holds_only_the_verified_bytes(tmp_path: Path, change: str) -> None:
    """Boot imported from the writable install tree after hashing it (Codex on PR #6522)."""
    from apps.plugins.installer import snapshot_python

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    manifest = install_archive(root, store.blobs[entry.archive_url], entry)
    verify_installed(root, manifest)
    routes = install_dir(root, manifest.plugin_id, manifest.version) / "python" / "apps" / "plugtest_mod" / "routes.py"
    if change == "swapped":  # written after the boot check, before the import
        routes.write_text("raise SystemExit('unsigned code ran')\n")
    dest = tmp_path / "snapshot"
    if change == "none":  # control: the copy is every listed Python file, byte for byte
        apps_root = snapshot_python(root, manifest, dest)
        assert (apps_root / "plugtest_mod" / "routes.py").read_bytes() == plugin.files[
            "python/apps/plugtest_mod/routes.py"
        ]
        return
    with pytest.raises(InstallError) as caught:
        snapshot_python(root, manifest, dest)
    assert caught.value.code == "tampered"


@pytest.mark.timeout(30)  # copying the sparse file whole would run for minutes and fill the temp disk
def test_a_python_file_grown_after_the_boot_check_is_never_copied_whole(tmp_path: Path) -> None:
    """The snapshot copied an installed file to EOF however far it had grown since boot hashed it (Codex on PR #6522)."""
    from apps.plugins.installer import snapshot_python

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    manifest = install_archive(root, store.blobs[entry.archive_url], entry)
    verify_installed(root, manifest)  # control: the build verifies before it grows
    routes = install_dir(root, manifest.plugin_id, manifest.version) / "python" / "apps" / "plugtest_mod" / "routes.py"
    with routes.open("r+b") as handle:
        handle.truncate(64 * 1024**3)
    with pytest.raises(InstallError) as caught:
        snapshot_python(root, manifest, tmp_path / "snapshot")
    assert caught.value.code == "tampered"


@pytest.mark.parametrize("size", ["small", "huge"])
def test_a_sideload_larger_than_the_unpacked_cap_is_refused_before_staging(tmp_path: Path, size: str) -> None:
    """A sideload staged and recorded a build boot would refuse as tampered (Codex on PR #6522)."""
    import json

    src = module_plugin().write_dir(tmp_path / "src")
    if size == "huge":
        big = src / "ui" / "big.bin"
        with big.open("wb") as handle:
            handle.truncate(600 * 1024 * 1024)  # sparse; refused from its size, never hashed or copied
        raw = json.loads((src / "opendj-plugin.json").read_text(encoding="utf-8"))
        raw["files"]["ui/big.bin"] = "0" * 64
        (src / "opendj-plugin.json").write_text(json.dumps(raw), encoding="utf-8")
    root = tmp_path / "plugins"
    if size == "small":  # control: the same source without the big file installs
        install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})
        return
    with pytest.raises(InstallError) as caught:
        install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})
    assert caught.value.code == "too-large"
    assert not (root / ".staging").exists() or not any((root / ".staging").iterdir())  # nothing was staged


def test_install_archive_unpacks_every_listed_file(tmp_path: Path) -> None:
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    manifest = install_archive(tmp_path, store.blobs[entry.archive_url], entry)
    base = install_dir(tmp_path, manifest.plugin_id, manifest.version)
    assert (base / "ui" / "index.js").read_bytes() == plugin.files["ui/index.js"]
    verify_installed(tmp_path, manifest)


_VERIFY_INSTALLED_CAPPED = """
import pickle, resource, sys
from pathlib import Path
from apps.plugins.installer import InstallError, verify_installed
manifest = pickle.loads(Path(sys.argv[2]).read_bytes())
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails
try:
    verify_installed(Path(sys.argv[1]), manifest)
    print("verified")
except InstallError as exc:
    print(exc.code)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_a_large_installed_file_is_hashed_without_reading_it_whole(tmp_path: Path) -> None:
    """Boot re-hashed each installed file from one whole-file read (Codex on PR #6522)."""
    import hashlib
    import pickle
    import subprocess

    from apps.plugins.manifest import manifest_from_dict

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    root = tmp_path / "plugins"
    installed = install_archive(root, store.blobs[_entry(store, tmp_path).archive_url], _entry(store, tmp_path))
    big = install_dir(root, installed.plugin_id, installed.version) / "ui" / "index.js"
    limit = 400 * 1024 * 1024
    with big.open("r+b") as handle:
        # Past the address-space limit but inside the 512 MiB unpacked cap; sparse, so no disk is used.
        handle.truncate(480 * 1024 * 1024)
    with big.open("rb") as handle:
        grown = hashlib.file_digest(handle, "sha256").hexdigest()
    for digest, expected in ((grown, "verified"), (plugin.manifest["files"]["ui/index.js"], "tampered")):
        wire = {**plugin.manifest, "files": {**plugin.manifest["files"], "ui/index.js": digest}}
        blob = tmp_path / "manifest.pickle"
        blob.write_bytes(pickle.dumps(manifest_from_dict(wire)))
        result = subprocess.run(
            [sys.executable, "-c", _VERIFY_INSTALLED_CAPPED, str(root), str(blob), str(limit)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode, result.stdout.strip()) == (0, expected), result.stderr


@pytest.mark.parametrize("staging", ["absent", "a-file"])
def test_a_file_in_the_staging_folders_place_is_cleared_at_boot(tmp_path: Path, staging: str) -> None:
    """Recovery returned early on a file-shaped .staging, so every later install failed (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, recover_replacements

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    root = tmp_path / "plugins"
    root.mkdir()
    if staging == "a-file":
        (root / STAGING_DIRNAME).write_bytes(b"left by a corrupted filesystem")
    assert recover_replacements(root, {}) == {}
    entry = _entry(store, tmp_path)
    installed = install_archive(root, store.blobs[entry.archive_url], entry)  # "absent" is the control
    verify_installed(root, installed)


_BACKUP_CAPPED = """
import pickle, resource, sys
from pathlib import Path
from apps.plugins.installer import receipt_written, verify_receipt
blob = pickle.loads(Path(sys.argv[2]).read_bytes())
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole receipt now fails
with receipt_written(Path(sys.argv[1]), blob["manifest"], blob["payload"], blob["signature"]):
    pass
verify_receipt(Path(sys.argv[1]), blob["manifest"], "stable", trusted=blob["trusted"])
print("replaced")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("receipt", ["real", "huge-index", "huge-signature"])
def test_an_oversized_old_receipt_is_replaced_without_reading_it_whole(tmp_path: Path, receipt: str) -> None:
    """Backing up the old receipt read it whole, past the caps verification uses (Codex on PR #6522)."""
    import pickle
    import subprocess

    from apps.plugins.installer import RECEIPTS_DIRNAME, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    entry = read.catalog.entries[0]
    installed = install_archive(root, store.blobs[entry.archive_url], entry)
    write_receipt(root, installed, read.payload, read.signature)
    limit = 1 << 29
    index = root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json"
    grown = {"huge-index": index, "huge-signature": index.with_name(index.name + ".sig")}.get(receipt)
    if grown is not None:
        with grown.open("r+b") as handle:
            handle.truncate(limit + (limit >> 2))  # past the address-space limit; sparse, so no disk is used
    blob = tmp_path / "blob.pickle"
    blob.write_bytes(
        pickle.dumps(
            {"manifest": installed, "payload": read.payload, "signature": read.signature, "trusted": store.trusted}
        )
    )
    result = subprocess.run(
        [sys.executable, "-c", _BACKUP_CAPPED, str(root), str(blob), str(limit)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout.strip()) == (0, "replaced"), result.stderr  # "real" is the control


_MANIFEST_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.installer import InstallError, preview_directory, read_installed_manifest
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole manifest now fails
for read in (lambda: read_installed_manifest(Path(sys.argv[1]), "opendj.test-mod", "1.0.0").version,
             lambda: preview_directory(Path(sys.argv[2]), environ={"MDT_PLUGIN_DEV": "1"})[0].version):
    try:
        print(read())
    except InstallError as exc:
        print(exc.code)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("manifest", ["real", "huge"])
def test_an_oversized_manifest_is_bad_manifest_without_reading_it_whole(tmp_path: Path, manifest: str) -> None:
    """An installed or sideloaded manifest was read whole before parsing (Codex on PR #6522)."""
    import subprocess

    from apps.plugins.manifest import MANIFEST_FILENAME

    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    root = tmp_path / "plugins"
    entry = _entry(store, tmp_path)
    install_archive(root, store.blobs[entry.archive_url], entry)
    source = plugin.write_dir(tmp_path / "src")
    limit = 1 << 29
    if manifest == "huge":
        for grown in (install_dir(root, "opendj.test-mod", "1.0.0") / MANIFEST_FILENAME, source / MANIFEST_FILENAME):
            with grown.open("r+b") as handle:
                handle.truncate(limit + (limit >> 2))  # past the address-space limit; sparse, so no disk is used
    result = subprocess.run(
        [sys.executable, "-c", _MANIFEST_CAPPED, str(root), str(source), str(limit)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    expected = ["1.0.0", "1.0.0"] if manifest == "real" else ["bad-manifest", "bad-manifest"]  # "real" is the control
    assert (result.returncode, result.stdout.split()) == (0, expected), result.stderr


_RESTORE_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.installer import recover_replacements
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole saved copy now fails
print(recover_replacements(Path(sys.argv[1]), {}))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
@pytest.mark.parametrize("saved", ["real", "huge"])
def test_an_oversized_saved_receipt_is_not_restored_whole(tmp_path: Path, saved: str) -> None:
    """Rolling back put a saved receipt back by reading it whole, past both receipt caps (Codex on PR #6522)."""
    import subprocess

    from apps.plugins.installer import RECEIPTS_DIRNAME, STAGING_DIRNAME, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    entry = read.catalog.entries[0]
    write_receipt(root, install_archive(root, store.blobs[entry.archive_url], entry), read.payload, read.signature)
    index = root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json"
    original = index.read_bytes()
    # The on-disk state of a replacement cut short: the old copy and its receipt saved aside, a new receipt written.
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    aside = root / STAGING_DIRNAME / f"{final.parent.name}@{final.name}"
    backup = Path(f"{aside}.receipt")
    backup.mkdir(parents=True)
    (backup / index.name).write_bytes(original)
    final.rename(Path(f"{aside}.previous"))
    index.write_bytes(b"{}")
    limit = 1 << 29
    if saved == "huge":
        with (backup / index.name).open("r+b") as handle:
            handle.truncate(limit + (limit >> 2))  # past the address-space limit; sparse, so no disk is used
    result = subprocess.run(
        [sys.executable, "-c", _RESTORE_CAPPED, str(root), str(limit)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode, result.stdout.strip()) == (0, "{}"), result.stderr
    assert final.is_dir()  # the old copy is back either way
    assert index.read_bytes() == original if saved == "real" else not index.exists()  # "real" is the control


_INSTALL_CAPPED = """
import pickle, resource, sys
from pathlib import Path
from apps.plugins.installer import install_archive, verify_installed
entry = pickle.loads(Path(sys.argv[2]).read_bytes())
archive = Path(sys.argv[3]).read_bytes()
limit = int(sys.argv[4])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # holding the unpacked payload now fails
verify_installed(Path(sys.argv[1]), install_archive(Path(sys.argv[1]), archive, entry))
print("installed")
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_a_highly_compressed_archive_installs_without_holding_its_payload(tmp_path: Path) -> None:
    """Every unpacked member was held in memory at once before staging (Codex on PR #6522)."""
    import hashlib
    import pickle
    import subprocess
    import zipfile

    class Deflated(BuiltPlugin):
        def archive(self, extra: dict[str, bytes] | None = None) -> bytes:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("opendj-plugin.json", self.manifest_bytes)
                for rel, data in self.files.items():
                    zf.writestr(rel, data)
            return buf.getvalue()

    limit = 1 << 29
    zeros = bytes(limit - (limit >> 2))  # 384 MiB unpacked, a few hundred KiB packed
    base = module_plugin()
    files = {**base.files, "private-path-redacted": zeros}
    listed = {**base.manifest["files"], "private-path-redacted": hashlib.sha256(zeros).hexdigest()}
    plugin = Deflated({**base.manifest, "files": listed}, files, base.listing, base.media)
    del zeros, files
    store = LocalStore()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    paths = tmp_path / "entry.pickle", tmp_path / "archive.zip"
    paths[0].write_bytes(pickle.dumps(entry))
    paths[1].write_bytes(store.blobs[entry.archive_url])
    assert len(store.blobs[entry.archive_url]) < 4 << 20
    argv = [sys.executable, "-c", _INSTALL_CAPPED, str(tmp_path / "plugins"), *map(str, paths), str(limit)]
    result = subprocess.run(argv, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    assert (result.returncode, result.stdout.strip()) == (0, "installed"), result.stderr


@pytest.mark.parametrize("route", ["sideload", "archive-check"])
def test_a_file_that_differs_from_its_listed_hash_is_refused_and_nothing_stays_staged(
    tmp_path: Path, route: str
) -> None:
    """Files are verified as they stream into staging; a mismatch must still refuse and leave nothing behind."""
    from apps.plugins.installer import STAGING_DIRNAME, check_archive

    plugin = module_plugin()
    root = tmp_path / "plugins"
    src = plugin.write_dir(tmp_path / "src")
    if route == "sideload":
        install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})  # control: the listed bytes install
        (src / "ui" / "index.js").write_bytes(b"export const changed = 1;\n")
        refuse = lambda: install_directory(root, src, environ={"MDT_PLUGIN_DEV": "1"})  # noqa: E731
    else:
        check_archive(plugin.archive())  # control: the listed bytes pass
        changed = {**plugin.files, "ui/index.js": b"export const changed = 1;\n"}
        refuse = lambda: check_archive(type(plugin)(plugin.manifest, changed).archive())  # noqa: E731
    with pytest.raises(InstallError) as caught:
        refuse()
    assert caught.value.code == "hash-mismatch"
    assert not any((root / STAGING_DIRNAME).glob("opendj.test-mod-*"))


def test_an_archive_not_matching_the_signed_hash_is_refused(tmp_path: Path) -> None:
    store, plugin = LocalStore(), module_plugin()
    store.publish("stable", [plugin])
    entry = _entry(store, tmp_path)
    with pytest.raises(InstallError) as exc:
        install_archive(tmp_path, plugin.archive(extra={"ui/x.js": b"1"}), entry)
    assert exc.value.code == "archive-mismatch"
    assert not (tmp_path / "opendj.test-mod").exists()


@pytest.mark.parametrize("prior", [False, True])
def test_a_failed_record_write_puts_the_receipt_back(tmp_path: Path, prior: bool) -> None:
    """A receipt written for a replacement must not outlive a state write that failed (Codex on PR #6522)."""
    from apps.plugins.installer import RECEIPTS_DIRNAME, receipt_written, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    store.publish("stable", [module_plugin(route="/pong")])
    new = _read(store, tmp_path / "cat2")
    manifest = new.catalog.entries[0].manifest
    root = tmp_path / "plugins"
    index = root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json"
    if prior:
        write_receipt(root, old.catalog.entries[0].manifest, old.payload, old.signature)
    with pytest.raises(OSError, match="state"), receipt_written(root, manifest, new.payload, new.signature):
        assert index.read_bytes() == new.payload
        raise OSError("state write failed")
    if prior:
        assert index.read_bytes() == old.payload
        assert index.with_name(index.name + ".sig").read_bytes() == old.signature
    else:
        assert not index.exists() and not index.with_name(index.name + ".sig").exists()
    with receipt_written(root, manifest, new.payload, new.signature):
        pass
    assert index.read_bytes() == new.payload  # control: a block that succeeds keeps the new receipt


def test_a_receipt_write_that_fails_part_way_puts_the_old_receipt_back(tmp_path: Path) -> None:
    """The index could be replaced and the signature write fail outside the rollback (Codex on PR #6522)."""
    from apps.plugins.installer import RECEIPTS_DIRNAME, receipt_written, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    store.publish("stable", [module_plugin(route="/pong")])
    new = _read(store, tmp_path / "cat2")
    root = tmp_path / "plugins"
    write_receipt(root, old.catalog.entries[0].manifest, old.payload, old.signature)
    index = root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json"
    with pytest.raises(TypeError), receipt_written(root, new.catalog.entries[0].manifest, new.payload, None):  # type: ignore[arg-type]
        pass  # the index lands, then the signature write raises
    assert index.read_bytes() == old.payload
    assert index.with_name(index.name + ".sig").read_bytes() == old.signature
