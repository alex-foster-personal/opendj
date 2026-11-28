"""PLUG-6522 store API: sideload consent, routing, updates, blocklists, channels.

[if] a module is installed through the API and the engine restarts [then] it loads and its UI slot is served, [else stop].
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.engine_core import test_plugin_store_api_support as _support
from tests.plugins.plugin_kit import restore_apps_path  # noqa: F401  (autouse fixture)

pytestmark = [
    pytest.mark.requirement(r)
    for r in ("PLUG-6522d", "PLUG-6522e", "PLUG-6522g", "PLUG-6522h", "PLUG-6522i", "PLUG-6522k")
]

MANIFEST_FILENAME = _support.MANIFEST_FILENAME
RUNTIME_STATE_ATTR = _support.RUNTIME_STATE_ATTR
StoreConfig = _support.StoreConfig
_UI_STREAM_CAPPED = _support._UI_STREAM_CAPPED
_boot = _support._boot
_install = _support._install
_installed = _support._installed
_shown_build = _support._shown_build
_sideload = _support._sideload
BASE = _support.BASE
LocalStore = _support.LocalStore
core = _support.core
data_plugin = _support.data_plugin
module_plugin = _support.module_plugin
mount_plugins = _support.mount_plugins
png_bytes = _support.png_bytes
symlink_or_skip = _support.symlink_or_skip
load_state = _support.load_state
plugins_dir = _support.plugins_dir
posix_permission_denial_supported = _support.posix_permission_denial_supported
save_state = _support.save_state


def test_a_labs_sideload_asks_for_the_same_consent_as_a_store_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sideload recorded the terms notice as read without asking (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    client = _boot(tmp_path, store)
    src = module_plugin(
        "opendj.lyrics-mod",
        channel="labs",
        tier=2,
        notice="Fetches lyrics from a service whose terms may not allow this use.",
    ).write_dir(tmp_path / "src")
    refused = _sideload(client, {"path": str(src), "accept_permissions": ["net:lan"]})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "labs-not-enabled")
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    refused = _sideload(client, {"path": str(src), "accept_permissions": ["net:lan"]})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "notice-not-acknowledged")
    written = tmp_path / "plugins" / "opendj.lyrics-mod"
    preview = client.post("/api/v1/plugins/sideload/preview", json={"path": str(src)}).json()
    assert preview["notice"].startswith("Fetches lyrics") and preview["permissions"] == ["net:lan"]
    assert not written.exists()  # a preview writes nothing
    body = {"path": str(src), "accept_permissions": ["net:lan"], "acknowledge_notice": True}
    # Consent covers only the build the preview showed: a source rebuilt since, even with the
    # same permissions and terms, is refused (Codex on PR #6522).
    rebuilt = module_plugin(
        "opendj.other-mod",
        version="2.0.0",
        channel="labs",
        tier=2,
        notice=preview["notice"],
    ).write_dir(tmp_path / "rebuilt")
    shown = (src / MANIFEST_FILENAME).read_bytes()
    (src / MANIFEST_FILENAME).write_bytes((rebuilt / MANIFEST_FILENAME).read_bytes())
    swapped = client.post("/api/v1/plugins/sideload", json={**body, "manifest_sha256": preview["manifest_sha256"]})
    assert (swapped.status_code, swapped.json()["detail"]["code"]) == (422, "source-changed")
    assert not written.exists() and not (tmp_path / "plugins" / "opendj.other-mod").exists()
    (src / MANIFEST_FILENAME).write_bytes(shown)  # the previewed build again
    ok = client.post("/api/v1/plugins/sideload", json={**body, "manifest_sha256": preview["manifest_sha256"]})
    assert ok.status_code == 200, ok.text  # control: the previewed build with its terms accepted installs
    assert written.is_dir()  # and the absence check above looked in the right place
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert (row["plugin_id"], row["load_status"]) == ("opendj.lyrics-mod", "loaded")


@pytest.mark.parametrize("async_register", [True, False])
def test_an_async_register_fails_the_plugin_instead_of_reporting_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, async_register: bool
) -> None:
    """An async register only built a coroutine and the plugin read as loaded (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin(async_register=async_register).write_dir(tmp_path / "src")
    _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    restarted = _boot(tmp_path, store)
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    if async_register:
        assert row["load_status"] == "failed" and "awaitable" in row["load_detail"], row
        assert restarted.get("/api/v1/plugtest/ping").status_code == 404
    else:
        assert row["load_status"] == "loaded"
        assert restarted.get("/api/v1/plugtest/ping").status_code == 200


@pytest.mark.parametrize(
    ("first", "extra", "status"),
    [
        ("/item/{thing_id}", [("get", "/item/{name}")], "conflict"),  # same match: second unreachable
        ("/item/{thing_id}", [("post", "/item/{name}")], "loaded"),  # control: another method
        ("/item/{thing_id}", [("get", "/item/{n:str}")], "conflict"),  # no converter means str
        ("/item/{thing_id}", [("get", "/item/special")], "conflict"),  # a parameter shadows a later literal
        ("/item/special", [("get", "/item/{name}")], "loaded"),  # control: the literal first is reachable
        ("/item/{thing_id}", [("get", "/item/{n:int}")], "conflict"),  # str matches every int
        ("/item/{n:int}", [("get", "/item/{name}")], "loaded"),  # control: each reaches its own segments
        ("/item/{thing_id}", [("get", "/item/{stem}.json")], "conflict"),  # a mixed segment is matched too
        ("/item/{stem}.json", [("get", "/item/{name}")], "loaded"),  # control: the narrower one first
        # too many combinations to try all: every parameter must still be sampled, not only the last ones
        ("/item/a/{b}/{c}/{d}/{e}/{f}/{g}", [("get", "/item/{a}/{b}/{c}/{d}/{e}/{f}/{g}")], "loaded"),
        ("/item/{a}/{b}/{c}/{d}/{e}/{f}/g", [("get", "/item/{a}/{b}/{c}/{d}/{e}/{f}/{g}")], "loaded"),
        ("/item/{a}/{b}/{c}/{d}/{e}/{f}/{g}", [("get", "/item/a/{b}/{c}/{d}/{e}/{f}/{g}")], "conflict"),
    ],
)
def test_a_plugin_cannot_declare_a_route_its_earlier_route_shadows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str, extra: list[tuple[str, str]], status: str
) -> None:
    """Starlette routes to the first match, so a shadowed route loads but is never called (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin(route=first, extra_routes=extra).write_dir(tmp_path / "src")
    _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == status, row["load_detail"]


@pytest.mark.parametrize(("needs", "code"), [("999.0.0", 409), ("0.0.1", 200)])
def test_a_sideload_for_a_newer_app_is_refused_before_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, needs: str, code: int
) -> None:
    """Sideload reported success, then the next boot refused it (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin(min_app_version=needs).write_dir(tmp_path / "src")
    response = _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    assert response.status_code == code, response.json()
    assert (tmp_path / "plugins" / "opendj.test-mod").is_dir() is (code == 200)
    if code != 200:
        assert response.json()["detail"]["code"] == "needs-newer-app"


@pytest.mark.parametrize(
    ("accepted", "code"),
    [(None, 422), ([], 422), (["net:lan", "fs:music"], 422), (["net:lan"], 200)],
)
def test_a_sideload_needs_exactly_the_builds_permissions_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, accepted: list[str] | None, code: int
) -> None:
    """Sideload granted every requested permission without asking (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    src = module_plugin().write_dir(tmp_path / "src")
    body: dict = {"path": str(src)}
    if accepted is not None:
        body["accept_permissions"] = accepted
    response = _sideload(_boot(tmp_path, LocalStore()), body)
    assert response.status_code == code, response.json()
    assert (tmp_path / "plugins" / "opendj.test-mod").is_dir() is (code == 200)
    if code != 200:
        assert response.json()["detail"]["code"] == "permissions-not-accepted"


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"prefix": "/taken", "package": "plugtest_v", "route": "/{name}"}, "conflict"),  # fails after import
        ({"route_prefix": "/elsewhere", "package": "plugtest_w"}, "failed"),  # register raises
        ({"package": "plugtest_x"}, "loaded"),  # control: a loaded plugin stays importable
    ],
)
def test_a_plugin_that_fails_after_import_leaves_nothing_importable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kwargs: dict, status: str
) -> None:
    """A failed plugin's package root stayed on apps.__path__ (Codex on PR #6522)."""
    import sys

    import apps

    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin(**kwargs).write_dir(tmp_path / "src")
    before = list(apps.__path__)
    _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == status, row["load_detail"]
    plugin_roots = [p for p in apps.__path__ if p not in before]
    module = f"apps.{kwargs['package']}"
    if status == "loaded":
        assert plugin_roots and module in sys.modules
        # It runs from the private copy hashed at boot, not the writable install tree (Codex on PR #6522).
        origin = sys.modules[module].__file__
        assert origin is not None
        ran = Path(origin)
        assert not ran.is_relative_to(tmp_path / "plugins")
        installed = tmp_path / "plugins" / "opendj.test-mod" / "1.0.0" / "python" / "apps" / kwargs["package"]
        assert ran.read_bytes() == (installed / "__init__.py").read_bytes()
    else:
        assert plugin_roots == [] and not any(n == module or n.startswith(module + ".") for n in sys.modules)


@pytest.mark.parametrize(
    ("stable", "labs", "shown"),
    [
        ("1.1.0", "1.0.0", ("1.1.0", "stable")),  # a promotion while labs still serves the old build
        ("1.0.0", "1.0.0", ("1.0.0", "stable")),  # a tie keeps the stable row
        ("1.0.0", "1.1.0-beta.1", ("1.1.0-beta.1", "labs")),  # control: a newer labs build still shows
    ],
)
def test_a_plugin_in_both_channels_shows_its_newer_build(
    tmp_path: Path, stable: str, labs: str, shown: tuple[str, str]
) -> None:
    """The labs row overwrote a newer stable row for opted-in users (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin(version=stable)])
    store.publish(
        "labs",
        [
            module_plugin(
                version=labs,
                channel="labs",
                tier=2,
                notice="Fetches lyrics from a service whose terms may not allow this use.",
            )
        ],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    (row,) = client.post("/api/v1/plugins/labs", json={"opt_in": True}).json()["plugins"]
    assert (row["available_version"], row["channel"]) == shown


def test_an_update_loads_its_new_code_in_a_later_app_in_the_same_process(tmp_path: Path) -> None:
    """The earlier build's modules stayed cached, so an update staged for the next start ran the old code (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin(route="/ping")])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert _boot(tmp_path, store).get("/api/v1/plugtest/ping").status_code == 200  # control: the first build loads
    store.publish("stable", [module_plugin(version="1.1.0", route="/pong")])
    client = _boot(tmp_path, store)  # the running build stays; the update is staged
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200  # a different version installs while the old one runs
    rebuilt = _boot(tmp_path, store)  # a later app built in this same process
    assert rebuilt.get("/api/v1/plugtest/pong").status_code == 200
    assert rebuilt.get("/api/v1/plugtest/ping").status_code == 404


def test_a_same_version_rebuild_is_offered_as_an_update(tmp_path: Path) -> None:
    """Corrected bytes under the installed version showed no Update, so a broken build could not be repaired (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    row = client.get("/api/v1/plugins", params={"refresh": True}).json()["plugins"][0]
    assert row["update_available"] is False  # control: the very build that is installed is no update
    store.publish("stable", [module_plugin(route="/pong")])  # same 1.0.0, different bytes
    row = client.get("/api/v1/plugins", params={"refresh": True}).json()["plugins"][0]
    assert (row["installed_version"], row["available_version"], row["update_available"]) == ("1.0.0", "1.0.0", True)
    assert _install(client).status_code == 200  # the offered rebuild installs
    row = client.get("/api/v1/plugins").json()["plugins"][0]
    assert row["update_available"] is False


@pytest.mark.parametrize("damage", [None, "drop-sig", "garble-sig"])
def test_a_store_build_refused_as_tampered_is_offered_its_repair(tmp_path: Path, damage: str | None) -> None:
    """A lost or broken receipt signature left the digest matching, so no repair was offered (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    sig = plugins_dir(tmp_path) / "receipts" / "opendj.test-mod" / "1.0.0.index.json.sig"
    if damage == "drop-sig":
        sig.unlink()
    elif damage == "garble-sig":
        sig.write_bytes(b"not a signature")
    client = _boot(tmp_path, store)
    row = client.get("/api/v1/plugins", params={"refresh": True}).json()["plugins"][0]
    if damage is None:  # control: an intact install that loaded is no update
        assert (row["load_status"], row["update_available"]) == ("loaded", False)
        return
    assert (row["load_status"], row["update_available"]) == ("tampered", True)
    assert _install(client).status_code == 200  # the offered repair installs
    row = client.get("/api/v1/plugins").json()["plugins"][0]
    assert (row["update_available"], row["pending"]) == (False, "update")  # repaired; it loads on restart
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert (row["load_status"], row["update_available"]) == ("loaded", False)


@pytest.mark.parametrize("cache_write", ["lands", "fails"])
def test_a_channel_verified_without_a_cache_is_still_required_at_boot(tmp_path: Path, cache_write: str) -> None:
    """Labs verified, but its cache write failed, so boot never required it and loaded a plugin it revoked (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert _boot(tmp_path, store).get("/api/v1/plugtest/ping").status_code == 200  # loads before labs is seen
    revoked = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}]
    store.publish("labs", [], blocklist=revoked)
    if cache_write == "fails":
        (plugins_dir(tmp_path) / "catalog" / "labs.cache.json").mkdir(parents=True)  # the write cannot land
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    client.get("/api/v1/plugins", params={"refresh": True})
    assert (plugins_dir(tmp_path) / "catalog" / "labs.newest.json").is_file()  # the labs index verified here
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    # Control: a cached labs blocklist blocks it; with no cache, boot waits for the catalog instead of loading.
    assert row["load_status"] == ("blocked" if cache_write == "lands" else "no-catalog")


@pytest.mark.parametrize("blocked_by", [None, "labs"])
def test_an_install_honors_every_cached_channels_blocklist(tmp_path: Path, blocked_by: str | None) -> None:
    """Boot applies every verified blocklist, so install must too (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    revoked = [{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}]
    store.publish("labs", [], blocklist=revoked if blocked_by else [])
    client = _boot(tmp_path, store)
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    client.get("/api/v1/plugins", params={"refresh": True})
    got = _install(client)
    if blocked_by is None:  # control: the same build installs when no channel revokes it
        assert got.status_code == 200, got.json()
        return
    assert (got.status_code, got.json()["detail"]["code"]) == (409, "blocked")


@pytest.mark.parametrize("labs_cache", ["kept", "deleted"])
def test_an_install_refuses_while_a_recorded_blocklist_channel_has_no_catalog(tmp_path: Path, labs_cache: str) -> None:
    """A channel recorded as blocklisting, with its cache gone, would refuse the install at boot; refuse it now (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    store.publish("labs", [])
    client = _boot(tmp_path, store)
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    client.get("/api/v1/plugins", params={"refresh": True})  # both channels verify and record their blocklists
    assert "labs" in load_state(plugins_dir(tmp_path)).blocklist_channels  # control: labs is recorded
    if labs_cache == "deleted":
        (plugins_dir(tmp_path) / "catalog" / "labs.cache.json").unlink()
        store.offline = True  # the labs catalog cannot be fetched again either
    got = _install(client)
    if labs_cache == "kept":  # control: the same install goes through while labs has its verified catalog
        assert got.status_code == 200, got.json()
        return
    assert got.status_code == 409, got.json()
    assert "opendj.test-mod" not in load_state(plugins_dir(tmp_path)).plugins


@pytest.mark.parametrize(
    "stuck",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                not posix_permission_denial_supported(os.name, getattr(os, "geteuid", None)),
                reason="needs a POSIX folder the process cannot write to (not root, not Windows)",
            ),
        ),
    ],
)
def test_an_update_succeeds_when_the_old_copy_cannot_be_removed_yet(tmp_path: Path, stuck: bool) -> None:
    """A cleanup failure after commit turned an installed update into a 500 (Codex on PR #6522).

    The failure is a real one from the filesystem, not a patched function:
    a stray receipt folder holding a file in a folder the process cannot write
    makes its removal raise after the old version folder has already gone, so
    cleanup stops part way.
    """
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    store.publish("stable", [module_plugin(version="1.1.0")])
    client.get("/api/v1/plugins", params={"refresh": True})
    root = plugins_dir(tmp_path)
    locked = root / "receipts" / "opendj.test-mod" / "stale" / "locked"
    if stuck:
        locked.mkdir(parents=True)
        (locked / "f").write_bytes(b"x")
        locked.chmod(0o500)
    try:
        got = _install(client)
    finally:
        if stuck:
            locked.chmod(0o700)  # let tmp_path cleanup remove it
    assert got.status_code == 200 and got.json()["version"] == "1.1.0"
    assert load_state(root).plugins["opendj.test-mod"].version == "1.1.0"
    assert not (root / "opendj.test-mod" / "1.0.0").exists()  # the old copy went before cleanup stopped
    receipts = sorted(p.name for p in (root / "receipts" / "opendj.test-mod").iterdir())
    assert ("stale" in receipts) is stuck  # control: with nothing stuck, cleanup finishes
    assert "1.1.0.index.json" in receipts


def test_a_hidden_labs_install_keeps_its_own_row_when_stable_lists_the_plugin(tmp_path: Path) -> None:
    """An older stable listing relabeled a hidden labs install as stable and offered a doomed Turn on (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    store.publish("labs", [module_plugin(version="1.1.0", channel="labs")])
    client = _boot(tmp_path, store)
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client, channel="labs").status_code == 200
    client.post("/api/v1/plugins/opendj.test-mod/disable")

    def row() -> dict:
        rows = client.get("/api/v1/plugins").json()["plugins"]
        return next(r for r in rows if r["plugin_id"] == "opendj.test-mod")

    assert (row()["channel"], row()["installed_version"]) == ("labs", "1.1.0")  # control: labs on
    assert client.post("/api/v1/plugins/labs", json={"opt_in": False}).status_code == 200
    shown = row()
    assert (shown["channel"], shown["installed_version"], shown["source"]) == ("labs", "1.1.0", "store:labs")


@pytest.mark.parametrize("stuck", [False, True])
def test_a_plugin_whose_interrupted_update_cannot_be_undone_stays_off(tmp_path: Path, stuck: bool) -> None:
    """A failed rollback at boot still loaded the new files under the old record (Codex on PR #6522).

    The failure is real: a link in the receipt folder's place makes the
    rollback refuse to restore the old receipt, while the loader still reads
    the new one through it.
    """
    import pickle
    import subprocess
    import sys

    from apps.plugins.catalog import CatalogCache, read_channel
    from tests.plugins.catalog_and_install_support import _CRASH

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    root = plugins_dir(tmp_path)
    store.publish("stable", [module_plugin(route="/pong")])  # a same-version rebuild
    new = read_channel(
        "stable", CatalogCache(tmp_path / "cat"), fetch=store.fetch, base_url=BASE, trusted=store.trusted
    )
    assert new.catalog is not None
    entry = new.catalog.entries[0]
    blob = tmp_path / "blob.pickle"
    blob.write_bytes(
        pickle.dumps(
            {
                "archive": store.blobs[entry.archive_url],
                "entry": entry,
                "payload": new.payload,
                "signature": new.signature,
            }
        )
    )
    result = subprocess.run(
        [sys.executable, "-c", _CRASH, str(root), str(blob), "crash", "-"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 9, result.stderr  # died with the new copy in and its record never saved
    if stuck:
        receipts = root / "receipts" / "opendj.test-mod"
        moved = tmp_path / "receipts-elsewhere"
        receipts.rename(moved)
        symlink_or_skip(receipts, moved, target_is_directory=True)
    restarted = _boot(tmp_path, store)
    outcome = getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    assert restarted.get("/api/v1/plugtest/pong").status_code == 404  # the unrecorded build never serves
    if stuck:
        assert outcome.status == "recovery-failed" and "could not be finished or undone" in outcome.detail
        assert restarted.get("/api/v1/plugtest/ping").status_code == 404
    else:  # control: the rollback lands and the recorded build loads
        assert outcome.status == "loaded"
        assert restarted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.test-mod"}


@pytest.mark.parametrize("sideloaded", ["2.0.0", "0.9.0"])
def test_a_sideload_row_describes_the_installed_build_unless_the_store_offers_a_newer_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sideloaded: str
) -> None:
    """A sideload newer than the catalog's build was shown with the older build's permissions (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    store.publish("stable", [module_plugin()])  # 1.0.0, net:lan
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    src = module_plugin(version=sideloaded, permissions=["fs:music"]).write_dir(tmp_path / "src")
    assert _sideload(client, {"path": str(src), "accept_permissions": ["fs:music"]}).status_code == 200
    row = next(r for r in client.get("/api/v1/plugins").json()["plugins"] if r["plugin_id"] == "opendj.test-mod")
    assert (row["installed_version"], row["available_version"]) == (sideloaded, "1.0.0")
    if sideloaded == "2.0.0":  # the older build's listing does not describe what is installed
        assert (row["update_available"], row["permissions"], row["listing"]) == (False, ["fs:music"], None)
    else:  # control: an update on offer still shows what the store's build asks for, and its listing
        assert (row["update_available"], row["permissions"]) == (True, ["net:lan"])
        assert row["listing"] is not None


@pytest.mark.parametrize("labs_cache", ["kept", "deleted", "corrupted"])
def test_a_revocation_from_the_other_channel_survives_losing_its_cache(tmp_path: Path, labs_cache: str) -> None:
    """Deleting the labs cache dropped its revocation of a stable build, which then loaded (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    store.publish("labs", [])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    store.publish(
        "labs", [], blocklist=[{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}]
    )
    client.get("/api/v1/plugins", params={"refresh": True})
    cached = plugins_dir(tmp_path) / "catalog" / "labs.cache.json"
    if labs_cache == "deleted":
        cached.unlink()
    elif labs_cache == "corrupted":
        cached.write_text("{}")
    restarted = _boot(tmp_path, store)
    outcome = getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    assert restarted.get("/api/v1/plugtest/ping").status_code == 404
    if labs_cache == "kept":  # control: the revocation applies while its catalog verifies
        assert outcome.status == "blocked"
    else:
        assert outcome.status == "no-catalog" and "labs catalog" in outcome.detail


def test_a_channel_that_never_verified_does_not_hold_back_stable_plugins(tmp_path: Path) -> None:
    """Control for the rule above: only channels that have verified here are required."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])  # no labs index is served at all
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert load_state(plugins_dir(tmp_path)).blocklist_channels == frozenset({"stable"})
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.test-mod"}
