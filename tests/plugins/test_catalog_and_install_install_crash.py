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


@pytest.mark.parametrize("crash", ["before-record", "after-record", "none", "after-commit", "corrupt-marker"])
def test_a_crash_before_the_records_land_restores_the_old_copy_and_receipt(tmp_path: Path, crash: str) -> None:
    """A crash after the second rename left new files and the old copy side by side (Codex on PR #6522).

    The crash point is the same for both "before" cases; what differs is whether
    the install record (saved last inside ``then``) already names the new install.
    """
    import pickle
    import subprocess
    import sys

    from apps.plugins.installer import (
        STAGING_DIRNAME,
        read_installed_manifest,
        recover_replacements,
        verify_receipt,
        write_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    old_entry = old.catalog.entries[0]
    old_archive = store.blobs[old_entry.archive_url]
    installed = install_archive(root, old_archive, old_entry)
    write_receipt(root, installed, old.payload, old.signature)
    store.publish("stable", [module_plugin(route="/pong")])
    new = _read(store, tmp_path / "cat2")
    new_entry = new.catalog.entries[0]
    blob = tmp_path / "blob.pickle"
    blob.write_bytes(
        pickle.dumps(
            {
                "archive": store.blobs[new_entry.archive_url],
                "entry": new_entry,
                "payload": new.payload,
                "signature": new.signature,
            }
        )
    )
    crashed = crash in {"before-record", "after-record", "corrupt-marker"}
    result = subprocess.run(
        [sys.executable, "-c", _CRASH, str(root), str(blob), "crash" if crashed else "ok", "-"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == (9 if crashed else 0), result.stderr
    if crash == "after-commit":  # died after the commit point, before the old copy and receipt copy were dropped
        aside, tag = root / STAGING_DIRNAME, "@".join(("opendj.test-mod", "1.0.0"))
        old_copy = install_archive(tmp_path / "old-root", old_archive, old_entry)
        shutil.copytree(install_dir(tmp_path / "old-root", "opendj.test-mod", old_copy.version), aside / f"{tag}.done")
        (aside / f"{tag}.receipt").mkdir()
        (aside / f"{tag}.receipt" / "1.0.0.index.json").write_bytes(old.payload)
        (aside / f"{tag}.receipt" / "1.0.0.index.json.sig").write_bytes(old.signature)
    if crash == "corrupt-marker":  # the record landed, but the marker naming it is not text (Codex on PR #6522)
        txn = root / STAGING_DIRNAME / ("@".join(("opendj.test-mod", "1.0.0")) + ".txn")
        assert txn.read_bytes() == b"new-install"  # control: the crash left a real marker to corrupt
        txn.write_bytes(b"\xff\xfe" + b"new-install")
    recorded = "new-install" if crash in {"after-record", "corrupt-marker"} else "old-install"
    assert recover_replacements(root, {"opendj.test-mod": ("1.0.0", recorded)}) == {}  # what boot does
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    # control: once the record or the commit point landed, the new build stands
    expected = old_entry if crash in {"before-record", "corrupt-marker"} else new_entry
    assert landed.to_wire() == expected.manifest.to_wire()
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)  # files and receipt agree: not tampered
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("point", ["after-receipt", "restoring-files", "files-back"])
def test_a_crash_during_rollback_is_rolled_back_again_at_boot(tmp_path: Path, point: str) -> None:
    """Files restored, receipt not yet: boot saw no open replacement and reported tampered (Codex on PR #6522).

    Each crash point is the real on-disk state a rollback leaves when the process
    dies there (the receipt goes back first, then the new copy goes, then the old
    copy returns), built from real installs with no part of the installer replaced.
    """
    from apps.plugins.installer import (
        STAGING_DIRNAME,
        read_installed_manifest,
        receipt_written,
        recover_replacements,
        verify_receipt,
    )

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    old_entry = old.catalog.entries[0]
    with receipt_written(root, old_entry.manifest, old.payload, old.signature):
        install_archive(root, store.blobs[old_entry.archive_url], old_entry)
    store.publish("stable", [module_plugin(route="/pong")])
    new_entry = _read(store, tmp_path / "cat2").catalog.entries[0]
    new_copy = install_archive(tmp_path / "new-root", store.blobs[new_entry.archive_url], new_entry)
    final = install_dir(root, "opendj.test-mod", "1.0.0")
    aside = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0"))
    aside.parent.mkdir(exist_ok=True)
    Path(f"{aside}.txn").write_text("new-install")  # the replacement's own id, never recorded
    final.rename(Path(f"{aside}.previous"))  # the old copy aside, its receipt already back in place
    if point == "after-receipt":  # the new copy is still in place
        shutil.copytree(install_dir(tmp_path / "new-root", "opendj.test-mod", new_copy.version), final)
    elif point == "files-back":  # the old copy is back; only the marker is left
        Path(f"{aside}.previous").rename(final)
    if point != "files-back":  # until the old files are back the replacement stays marked open
        assert Path(f"{aside}.previous").is_dir()
    recover_replacements(root, {"opendj.test-mod": ("1.0.0", "old-install")})  # what boot does
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    assert landed.to_wire() == old_entry.manifest.to_wire()
    verify_installed(root, landed)
    verify_receipt(root, landed, "stable", trusted=store.trusted)  # files and receipt agree: not tampered
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("blocked", [False, True])
def test_a_failed_rename_after_the_records_landed_still_reports_the_install(tmp_path: Path, blocked: bool) -> None:
    """A rename failing after the records were saved reported a landed install as failed (Codex on PR #6522).

    The failure is real: a non-empty folder at the .done path makes the rename
    of .previous fail on every platform, as a locked folder does on Windows.
    """
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest, recover_replacements

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old_entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    install_archive(root, store.blobs[old_entry.archive_url], old_entry)
    store.publish("stable", [module_plugin(route="/pong")])
    new_entry = _read(store, tmp_path / "cat2").catalog.entries[0]
    done = root / STAGING_DIRNAME / "@".join(("opendj.test-mod", "1.0.0.done"))

    def records() -> None:  # the install record lands, then something holds the .done path
        if blocked:
            (done / "held").mkdir(parents=True)

    landed = install_archive(root, store.blobs[new_entry.archive_url], new_entry, then=records, install_id="new")
    assert landed.to_wire() == new_entry.manifest.to_wire()
    verify_installed(root, read_installed_manifest(root, "opendj.test-mod", "1.0.0"))
    if blocked:  # the hold clears; the next boot commits what the record names
        shutil.rmtree(done)
        recover_replacements(root, {"opendj.test-mod": ("1.0.0", "new")})
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    assert landed.to_wire() == new_entry.manifest.to_wire()
    verify_installed(root, landed)
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("record_saved", [False, True])
def test_a_crash_installing_a_new_version_keeps_whichever_version_the_record_names(
    tmp_path: Path, record_saved: bool
) -> None:
    """A record already naming the new version still had its files rolled back, leaving none (Codex on PR #6522)."""
    import pickle
    import subprocess
    import sys

    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest, recover_replacements, sweep_unrecorded

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    old = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    old_entry = old.catalog.entries[0]
    install_archive(root, store.blobs[old_entry.archive_url], old_entry)
    store.publish("stable", [module_plugin(version="1.1.0")])
    new = _read(store, tmp_path / "cat2")
    new_entry = new.catalog.entries[0]
    blob = tmp_path / "blob.pickle"
    blob.write_bytes(
        pickle.dumps(
            {
                "archive": store.blobs[new_entry.archive_url],
                "entry": new_entry,
                "payload": new.payload,
                "signature": new.signature,
            }
        )
    )
    result = subprocess.run(
        [sys.executable, "-c", _CRASH, str(root), str(blob), "crash", "-"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr
    record = ("1.1.0", "new-install") if record_saved else ("1.0.0", "old-install")
    recover_replacements(root, {"opendj.test-mod": record})  # boot order: recover, then sweep
    sweep_unrecorded(root, {"opendj.test-mod": record[0]})
    landed = read_installed_manifest(root, "opendj.test-mod", record[0])
    verify_installed(root, landed)
    assert sorted(p.name for p in (root / "opendj.test-mod").iterdir()) == [record[0]]
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []


@pytest.mark.parametrize("fails", [False, True])
def test_the_old_copy_stays_until_the_callers_records_land(tmp_path: Path, fails: bool) -> None:
    """The backup was deleted before the receipt and state writes, so their failure left a mismatch (Codex on PR #6522)."""
    from apps.plugins.installer import STAGING_DIRNAME, read_installed_manifest

    store, old = LocalStore(), module_plugin()
    store.publish("stable", [old])
    entry = _entry(store, tmp_path)
    root = tmp_path / "plugins"
    install_archive(root, store.blobs[entry.archive_url], entry)
    new = module_plugin(route="/pong")  # same id and version, different code
    store.publish("stable", [new])
    new_entry = _read(store, tmp_path / "cat2").catalog.entries[0]

    def records() -> None:
        assert install_dir(root, "opendj.test-mod", "1.0.0").is_dir()  # runs with the new files in place
        if fails:
            raise OSError("disk full writing the receipt")

    if fails:
        with pytest.raises(OSError, match="disk full"):
            install_archive(root, store.blobs[new_entry.archive_url], new_entry, then=records)
    else:
        install_archive(root, store.blobs[new_entry.archive_url], new_entry, then=records)
    landed = read_installed_manifest(root, "opendj.test-mod", "1.0.0")
    expected = old if fails else new  # control: success really replaces
    assert landed.to_wire() == parse_manifest(expected.manifest_bytes).to_wire()
    assert old.manifest_bytes != new.manifest_bytes  # the two builds really differ
    verify_installed(root, landed)
    assert sorted(p.name for p in (root / STAGING_DIRNAME).iterdir()) == []
