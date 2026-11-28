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


def test_a_signed_index_is_read_and_cached(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path)
    assert read.fault is None and not read.stale
    assert [e.manifest.plugin_id for e in read.catalog.entries] == ["opendj.test-mod"]
    assert (tmp_path / "catalog" / "stable.cache.json").exists()


def test_an_index_signed_by_another_key_is_refused_and_not_cached(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()], sign_with=Ed25519PrivateKey.generate())
    read = _read(store, tmp_path)
    assert read.catalog is None
    assert read.fault.code == "bad-signature"
    assert not (tmp_path / "catalog" / "stable.cache.json").exists()


def test_a_tampered_index_fails_verification(tmp_path: Path) -> None:
    store = LocalStore()
    index = store.publish("stable", [module_plugin()])
    store.blobs[f"{BASE}/stable.json"] = index.replace(b"Test Module", b"Evil Module")
    assert _read(store, tmp_path).fault.code == "bad-signature"


def test_with_no_compiled_in_key_every_catalog_is_a_named_fault(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    store.offline = True  # proves no fetch happens: offline would read "unreachable"
    read = read_channel("stable", CatalogCache(tmp_path), fetch=store.fetch, base_url=BASE)
    assert read.catalog is None
    assert read.fault is not None and read.fault.code == "no-trusted-key"


def test_a_labs_plugin_cannot_ride_the_stable_index(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish(
        "stable",
        [
            module_plugin(
                channel="labs", tier=2, notice="Fetches lyrics from a service whose terms may not allow this use."
            )
        ],
    )
    read = _read(store, tmp_path)
    assert read.catalog is None and read.fault.code == "bad-index"


@pytest.mark.parametrize(
    ("row", "ok"),
    [
        ({"id": "opendj.test-mod", "versions": ["1.0.0"]}, True),  # control
        ({"id": "opendj.test-mod", "versions": []}, True),  # every version
        ({"id": "opendj.test-mod", "versions": ["v1.0.0"]}, False),
        ({"id": "opendj.test-mod", "versions": ["1.0"]}, False),
        ({"id": "OpenDJ.Test-Mod", "versions": ["1.0.0"]}, False),
        ({"id": "", "versions": []}, False),
        # `$` also matches before a final newline; these never equal a real id or version (Codex on PR #6522)
        ({"id": "opendj.test-mod\n", "versions": []}, False),
        ({"id": "opendj.test-mod", "versions": ["1.0.0\n"]}, False),
    ],
)
def test_a_blocklist_row_that_could_match_nothing_is_refused(tmp_path: Path, row: dict, ok: bool) -> None:
    """A typo'd revocation would sign and publish, then block nothing (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()], blocklist=[{**row, "reason": "vulnerable"}])
    read = _read(store, tmp_path)
    if ok:
        assert read.fault is None and read.catalog.blocklist
    else:
        assert read.catalog is None and read.fault.code == "bad-index"


@pytest.mark.parametrize(
    ("where", "key"),
    [(None, None), ("index", "blockist"), ("index", "block_list"), ("entry", "archive_sha"), ("block", "version")],
)
def test_a_signed_index_with_an_unknown_key_is_refused(tmp_path: Path, where: str | None, key: str | None) -> None:
    """A misspelled "blocklist" signed as no revocations at all (Codex on PR #6522)."""
    import json

    from apps.plugins.signing import sign
    from tests.plugins.plugin_kit import KEY_ID

    store = LocalStore()
    row = {"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}
    index = json.loads(store.publish("stable", [module_plugin()], blocklist=[row]))
    if where == "index":
        index[key] = index.pop("blocklist")
    elif where == "entry":
        index["plugins"][0][key] = index["plugins"][0]["archive_sha256"]
    elif where == "block":
        index["blocklist"][0][key] = index["blocklist"][0].pop("versions")
    payload = json.dumps(index).encode()
    store.blobs[f"{BASE}/stable.json"] = payload
    store.blobs[f"{BASE}/stable.json.sig"] = sign(payload, store.key, KEY_ID)
    read = _read(store, tmp_path)
    if where is None:  # control: the same index, re-signed unchanged, reads and blocks
        assert read.fault is None and read.catalog.blocklist[0].blocks("opendj.test-mod", "1.0.0")
    else:
        assert key is not None and read.catalog is None and read.fault.code == "bad-index" and key in str(read.fault)


@pytest.mark.parametrize("padding", [16, 64 * 1024])
def test_a_signature_larger_than_a_receipt_may_hold_is_never_cached(tmp_path: Path, padding: int) -> None:
    """A whitespace-padded signature verified and cached, then its receipt failed as tampered at boot (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    sig = f"{BASE}/stable.json.sig"
    store.blobs[sig] = store.blobs[sig] + b" " * padding  # still the same valid JSON document
    read = _read(store, tmp_path)
    if padding == 16:  # control: a little padding is under the cap, so the index reads and caches
        assert read.fault is None and (tmp_path / "catalog" / "stable.cache.json").is_file()
        return
    assert read.catalog is None and read.fault.code == "too-large"
    assert not (tmp_path / "catalog" / "stable.cache.json").exists()


@pytest.mark.parametrize("padding", [16, 65536])
def test_a_cached_signature_larger_than_a_receipt_may_hold_is_refused(tmp_path: Path, padding: int) -> None:
    """A cache file holding a padded signature was installed from, then failed boot as tampered (Codex on PR #6522)."""
    import base64

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    assert _read(store, tmp_path).fault is None
    cache_file = tmp_path / "catalog" / "stable.cache.json"
    raw = json.loads(cache_file.read_bytes())
    signature = base64.b64decode(raw["signature"]) + b" " * padding  # still the same valid JSON document
    raw["signature"] = base64.b64encode(signature).decode("ascii")
    cache_file.write_text(json.dumps(raw), encoding="utf-8", newline="")
    if padding == 16:  # control: under the cap, the cached index still loads
        assert CatalogCache(tmp_path).load("stable") is not None
        return
    with pytest.raises(CatalogError) as caught:
        CatalogCache(tmp_path).load("stable")
    assert caught.value.code == "bad-cache"


@pytest.mark.parametrize("digest", ["g" * 64, "A" * 64, "a" * 63, None])
def test_an_archive_digest_must_be_lowercase_hex_sha256(tmp_path: Path, digest: str | None) -> None:
    """A 64-character typo signed an archive nothing can match (Codex on PR #6522)."""
    import json

    from apps.plugins.signing import sign
    from tests.plugins.plugin_kit import KEY_ID

    store = LocalStore()
    index = json.loads(store.publish("stable", [module_plugin()]))
    assert _read(store, tmp_path / "ok").fault is None  # control: the real digest
    index["plugins"][0]["archive_sha256"] = digest
    payload = json.dumps(index).encode()
    store.blobs[f"{BASE}/stable.json"] = payload
    store.blobs[f"{BASE}/stable.json.sig"] = sign(payload, store.key, KEY_ID)
    read = _read(store, tmp_path / "bad")
    assert read.catalog is None and read.fault.code == "bad-index"


def test_offline_serves_the_verified_cache_marked_stale(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    assert _read(store, tmp_path).fault is None
    store.offline = True
    read = _read(store, tmp_path)
    assert read.catalog is not None and read.stale and read.fault.code == "unreachable"


@pytest.mark.parametrize("stamp", [b"not json", b"\xff\xfe", b'{"fetched_at": "x", "payload": "", "signature": ""}'])
def test_a_corrupt_cache_is_a_named_fault_not_a_crash(tmp_path: Path, stamp: bytes) -> None:
    """The cache is read at boot; a bad file must not stop the engine (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    assert _read(store, tmp_path).fault is None
    assert _read(store, tmp_path, refresh=False).catalog is not None  # control
    (tmp_path / "catalog" / "stable.cache.json").write_bytes(stamp)
    read = _read(store, tmp_path, refresh=False)
    assert read.catalog is None and read.fault is not None and read.fault.code == "bad-cache"


_LOAD_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.catalog import CatalogCache, CatalogError
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole file now fails
try:
    CatalogCache(Path(sys.argv[1])).load("stable")
except CatalogError as exc:
    print(exc.code)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_an_oversized_cache_is_refused_without_reading_it_whole(tmp_path: Path) -> None:
    """A huge (here sparse) cache file must become ``bad-cache``, not an allocation of its size (Codex on PR #6522)."""
    import subprocess

    from apps.plugins.catalog import MAX_CACHE_BYTES

    root = tmp_path / "plugins"
    cache = root / "catalog" / "stable.cache.json"
    cache.parent.mkdir(parents=True)
    limit = 1 << 30

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", _LOAD_CAPPED, str(root), str(limit)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    cache.write_bytes(b"x" * (MAX_CACHE_BYTES + 1))  # control: just over the cap, still read under the limit
    control = run()
    assert (control.returncode, control.stdout.strip()) == (0, "bad-cache"), control.stderr
    with cache.open("r+b") as handle:
        handle.truncate(4 * limit)  # far past the address-space limit, without using the disk
    result = run()
    assert (result.returncode, result.stdout.strip()) == (0, "bad-cache"), result.stderr


_VERIFY_CAPPED = """
import pickle, resource, sys
from pathlib import Path
from apps.plugins.installer import InstallError, verify_receipt
blob = pickle.loads(Path(sys.argv[2]).read_bytes())
limit = int(sys.argv[3])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole receipt now fails
try:
    verify_receipt(Path(sys.argv[1]), blob["manifest"], "stable", trusted=blob["trusted"])
except InstallError as exc:
    print(exc.code)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_an_oversized_install_receipt_is_tampered_without_reading_it_whole(tmp_path: Path) -> None:
    """A huge (here sparse) receipt must be ``tampered``, not an allocation of its size (Codex on PR #6522)."""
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
    blob = tmp_path / "blob.pickle"
    blob.write_bytes(pickle.dumps({"manifest": installed, "trusted": store.trusted}))
    limit = 1 << 30

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", _VERIFY_CAPPED, str(root), str(blob), str(limit)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    control = run()
    assert (control.returncode, control.stdout.strip()) == (0, ""), control.stderr  # control: the real receipt verifies
    index = root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json"
    for receipt in (index, index.with_name(index.name + ".sig")):
        original = receipt.read_bytes()
        with receipt.open("r+b") as handle:
            handle.truncate(4 * limit)  # far past the address-space limit, without using the disk
        result = run()
        assert (result.returncode, result.stdout.strip()) == (0, "tampered"), (receipt.name, result.stderr)
        receipt.write_bytes(original)


_ARCHIVE_SHA_CAPPED = """
import resource, sys
from pathlib import Path
from apps.plugins.installer import receipt_archive_sha256
limit = int(sys.argv[2])
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))  # an allocation of the whole receipt now fails
print(receipt_archive_sha256(Path(sys.argv[1]), "opendj.test-mod", "1.0.0"))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_an_oversized_receipt_reads_as_no_archive_digest_without_reading_it_whole(tmp_path: Path) -> None:
    """The store row's receipt read is capped too: a huge receipt is unreadable, not an allocation (Codex on PR #6522)."""
    import subprocess

    from apps.plugins.installer import RECEIPTS_DIRNAME, write_receipt

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    read = _read(store, tmp_path / "cat")
    root = tmp_path / "plugins"
    entry = read.catalog.entries[0]
    write_receipt(root, install_archive(root, store.blobs[entry.archive_url], entry), read.payload, read.signature)
    limit = 1 << 30

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-c", _ARCHIVE_SHA_CAPPED, str(root), str(limit)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    control = run()
    assert (control.returncode, control.stdout.strip()) == (0, entry.archive_sha256), (
        control.stderr
    )  # control: it reads
    with (root / RECEIPTS_DIRNAME / "opendj.test-mod" / "1.0.0.index.json").open("r+b") as handle:
        handle.truncate(4 * limit)  # far past the address-space limit, without using the disk
    result = run()
    assert (result.returncode, result.stdout.strip()) == (0, "None"), result.stderr


def test_an_unknown_app_version_fails_closed() -> None:
    from apps.plugins.installer import check_app_version
    from apps.plugins.manifest import manifest_from_dict

    manifest = manifest_from_dict(module_plugin(min_app_version="1.2.0").manifest)
    check_app_version(manifest, "1.2.0")  # control: exactly the minimum
    for running in ("1.1.9", "unknown"):
        with pytest.raises(InstallError, match=r"needs Open DJ 1\.2\.0"):
            check_app_version(manifest, running)


def test_a_hook_that_returns_an_awaitable_fails_the_plugin(tmp_path: Path) -> None:
    """`lambda: warm_up()` passes iscoroutinefunction, yet nothing would run (Codex on PR #6522)."""
    from apps.plugins.host import LoadOutcome, PluginHost, PluginRuntime
    from apps.plugins.manifest import manifest_from_dict

    async def warm_up() -> None:
        return None

    for hook, status in ((lambda: None, "loaded"), (lambda: warm_up(), "failed")):  # noqa: PLW0108  (the wrapper is the case)
        host = PluginHost(manifest=manifest_from_dict(module_plugin().manifest), data_dir=tmp_path)
        host.on_startup(hook)
        runtime = PluginRuntime(
            plugins_dir=tmp_path,
            hosts={"opendj.test-mod": host},
            outcomes={"opendj.test-mod": LoadOutcome("opendj.test-mod", "1.0.0", "loaded")},
        )
        runtime.run_startup()
        assert runtime.outcomes["opendj.test-mod"].status == status


def test_the_cache_holds_one_generation_per_channel(tmp_path: Path) -> None:
    """Index and signature in one file, so a crash or a race cannot mix them (Codex on PR #6522)."""
    cache = CatalogCache(tmp_path)
    cache.store("stable", b"index-a", b"sig-a", 1.0)
    cache.store("stable", b"index-b", b"sig-b", 2.0)
    assert cache.load("stable") == (b"index-b", b"sig-b", 2.0)
    assert [p.name for p in (tmp_path / "catalog").iterdir()] == ["stable.cache.json"]


def test_async_lifecycle_hooks_are_refused(tmp_path: Path) -> None:
    """An async hook would only create a coroutine and report success (Codex on PR #6522)."""
    from apps.plugins.host import PluginHost, PluginRegistrationError
    from apps.plugins.manifest import manifest_from_dict

    host = PluginHost(manifest=manifest_from_dict(module_plugin().manifest), data_dir=tmp_path)
    host.on_startup(lambda: None)  # control

    async def warm_up() -> None:
        return None

    with pytest.raises(PluginRegistrationError, match="not async"):
        host.on_startup(warm_up)
    with pytest.raises(PluginRegistrationError, match="not async"):
        host.on_shutdown(warm_up)


def test_state_flags_must_be_real_booleans(tmp_path: Path) -> None:
    """bool("false") is True; a hand-edited state must not turn a plugin on (Codex on PR #6522)."""
    import json

    from apps.plugins.state import STATE_FILENAME, StateFileError, load_state

    row = {
        "plugin_id": "opendj.test-mod",
        "version": "1.0.0",
        "enabled": False,
        "source": "store:stable",
        "installed_at": "2026-10-13T00:00:00+00:00",
        "granted_permissions": [],
    }
    path = tmp_path / STATE_FILENAME
    path.write_text(json.dumps({"schema": 1, "labs_opt_in": False, "plugins": {"opendj.test-mod": row}}))
    assert load_state(tmp_path).plugins["opendj.test-mod"].enabled is False  # control
    path.write_text(json.dumps({"schema": 1, "plugins": {"opendj.test-mod": {**row, "enabled": "false"}}}))
    with pytest.raises(StateFileError, match="'enabled' must be true or false"):
        load_state(tmp_path)


def test_never_fetched_is_a_fault_not_an_empty_store(tmp_path: Path) -> None:
    read = _read(LocalStore(offline=True), tmp_path)
    assert read.catalog is None and read.fault.code == "unreachable"


def test_parse_index_rejects_the_wrong_channel_label() -> None:
    store = LocalStore()
    index = store.publish("labs", [])
    with pytest.raises(CatalogError, match="fetched as 'stable'"):
        parse_index(index, store.blobs[f"{BASE}/labs.json.sig"], "stable", trusted=store.trusted)
