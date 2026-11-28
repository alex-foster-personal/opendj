"""PLUG-6522 store API: tamper resistance, startup failures, uninstall, sideload basics.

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


@pytest.mark.parametrize("source", ["store", "sideload"])
def test_an_update_keeps_a_disabled_plugin_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """Updating a plugin the user turned off turned it back on (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})

    def put(version: str):
        if source == "store":
            store.publish("stable", [module_plugin(version=version)])
            client.get("/api/v1/plugins", params={"refresh": True})
            return _install(client)
        src = module_plugin(version=version).write_dir(tmp_path / f"src-{version}")
        return _sideload(client, {"path": str(src), "accept_permissions": ["net:lan"]})

    first = put("1.0.0")
    assert first.status_code == 200 and first.json()["enabled"] is True  # control: a new install is on
    assert client.post("/api/v1/plugins/opendj.test-mod/disable").status_code == 200
    updated = put("1.1.0")
    assert updated.status_code == 200, updated.text
    assert updated.json()["enabled"] is False
    assert load_state(plugins_dir(tmp_path)).plugins["opendj.test-mod"].enabled is False
    assert _boot(tmp_path, store).get("/api/v1/plugtest/ping").status_code == 404


def test_a_plugin_for_a_newer_app_is_refused(tmp_path: Path) -> None:
    """min_app_version had no consumer (Codex on PR #6522)."""
    store = LocalStore()
    store.publish(
        "stable",
        [
            module_plugin(min_app_version="999.0.0"),
            module_plugin("opendj.old-ok", package="plugtest_ok", prefix="/plugok", min_app_version="0.0.1"),
        ],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    refused = _install(client)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "needs-newer-app"
    assert _install(client, "opendj.old-ok").status_code == 200  # control


def test_a_data_plugin_is_installed_but_never_claimed_running(tmp_path: Path) -> None:
    """Nothing reads data plugins yet, so "loaded" would be a lie (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [data_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    body = {"channel": "stable", "accept_permissions": [], "archive_sha256": _shown_build(client, "opendj.test-data")}
    assert client.post("/api/v1/plugins/opendj.test-data/install", json=body).status_code == 200
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert (row["installed_version"], row["load_status"]) == ("1.0.0", "no-consumer")


def test_uninstall_also_removes_the_receipt(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    _install(client)
    receipts = plugins_dir(tmp_path) / "receipts" / "opendj.test-mod"
    assert sorted(p.name for p in receipts.iterdir()) == ["1.0.0.index.json", "1.0.0.index.json.sig"]
    client.delete("/api/v1/plugins/opendj.test-mod")
    assert not receipts.exists()


def test_a_blocklisted_version_is_not_loaded(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    _install(client)
    store.publish(
        "stable",
        [module_plugin()],
        blocklist=[{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}],
    )
    client.get("/api/v1/plugins", params={"refresh": True})
    restarted = _boot(tmp_path, store)
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert (row["load_status"], row["load_detail"]) == ("blocked", "leaks the library")
    assert restarted.get("/api/v1/plugtest/ping").status_code == 404


def test_a_labs_sideload_obeys_the_labs_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A labs module recorded as a sideload still needs labs on, at boot and to opt out (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    client = _boot(tmp_path, store)
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    notice = "Fetches lyrics from a service whose terms may not allow this use."
    src = module_plugin(channel="labs", tier=2, notice=notice).write_dir(tmp_path / "src")
    body = {"path": str(src), "accept_permissions": ["net:lan"], "acknowledge_notice": True}
    assert _sideload(client, body).status_code == 200
    left = client.post("/api/v1/plugins/labs", json={"opt_in": False})
    assert left.status_code == 409 and left.json()["detail"]["code"] == "labs-module-enabled"
    root = plugins_dir(tmp_path)
    loads = _boot(tmp_path, store)  # control: labs on, it loads
    assert getattr(loads.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"].status == "loaded"
    state = load_state(root)
    save_state(root, replace(state, labs_opt_in=False))  # e.g. a state written before this rule
    held = getattr(_boot(tmp_path, store).app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    assert held.status == "labs-not-enabled", held
    refused = _boot(tmp_path, store).post("/api/v1/plugins/opendj.test-mod/enable")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "labs-not-enabled"


@pytest.mark.parametrize(
    ("drift", "code"),
    [
        ({"granted_permissions": ()}, "permissions-not-accepted"),
        ({"granted_permissions": ("net:lan", "library:read")}, "permissions-not-accepted"),
        ({"notice_acknowledged": False}, "notice-not-acknowledged"),
        ({"accepted_notice_sha256": hashlib.sha256(b"An older notice.").hexdigest()}, "notice-not-acknowledged"),
    ],
    ids=["fewer-permissions", "other-permissions", "notice-unacknowledged", "other-notice-accepted"],
)
def test_a_plugin_whose_recorded_consent_does_not_cover_it_stays_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    drift: dict[str, object],
    code: str,
) -> None:
    """Boot re-checks recorded consent against the verified build, e.g. after a restored state (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    client = _boot(tmp_path, store)
    client.post("/api/v1/plugins/labs", json={"opt_in": True})
    notice = "Fetches lyrics from a service whose terms may not allow this use."
    src = module_plugin(channel="labs", tier=2, notice=notice).write_dir(tmp_path / "src")
    body = {"path": str(src), "accept_permissions": ["net:lan"], "acknowledge_notice": True}
    assert _sideload(client, body).status_code == 200
    loads = _boot(tmp_path, store)  # control: the consent it was installed with covers it
    assert getattr(loads.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"].status == "loaded"
    root = plugins_dir(tmp_path)
    state = load_state(root)
    record = replace(state.plugins["opendj.test-mod"], **drift)  # type: ignore[arg-type]
    save_state(root, state.with_plugin(record))
    booted = _boot(tmp_path, store)
    held = getattr(booted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    assert held.status == code, held
    assert booted.get("/api/v1/plugtest/ping").status_code == 404


def test_a_plugin_whose_api_schema_cannot_be_built_fails_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The engine's whole OpenAPI schema is built after mounting, so a plugin's must be checked first (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin(bad_schema=True).write_dir(tmp_path / "src")
    assert _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]}).status_code == 200
    booted = _boot(tmp_path, store)
    outcome = getattr(booted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    assert outcome.status == "bad-schema", outcome
    assert "/api/v1/plugins" in booted.app.openapi()["paths"]  # the engine's own schema still builds
    assert booted.get("/api/v1/plugtest/ping").status_code == 404


def test_a_plugin_that_fails_its_schema_check_frees_its_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A module rejected for its schema claims no route, so a later one on the same path loads (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    client = _boot(tmp_path, store)
    bad = module_plugin("opendj.a-mod", package="plugtest_a", bad_schema=True).write_dir(tmp_path / "a")
    good = module_plugin("opendj.b-mod", package="plugtest_b").write_dir(tmp_path / "b")
    later = module_plugin("opendj.c-mod", package="plugtest_c").write_dir(tmp_path / "c")
    for src in (bad, good, later):
        assert _sideload(client, {"path": str(src), "accept_permissions": ["net:lan"]}).status_code == 200
    booted = _boot(tmp_path, store)
    outcomes = getattr(booted.app.state, RUNTIME_STATE_ATTR).outcomes
    assert (outcomes["opendj.a-mod"].status, outcomes["opendj.b-mod"].status) == ("bad-schema", "loaded"), outcomes
    assert outcomes["opendj.c-mod"].status == "conflict", outcomes  # control: a module that mounts still holds them
    assert booted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.b-mod"}


def test_a_version_that_failed_to_load_can_be_replaced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only resident code blocks a same-version reinstall (Codex on PR #6522)."""
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    body = {"accept_permissions": ["net:lan"]}
    broken = module_plugin(route_prefix="/elsewhere").write_dir(tmp_path / "broken")
    assert _sideload(_boot(tmp_path, store), {"path": str(broken), **body}).status_code == 200
    failed = _boot(tmp_path, store)
    assert getattr(failed.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"].status == "failed"
    row = failed.get("/api/v1/plugins").json()["plugins"][0]
    assert row["pending"] is None  # control: nothing changed since boot, so no restart is asked for
    fixed = module_plugin().write_dir(tmp_path / "fixed")
    replaced = _sideload(failed, {"path": str(fixed), **body})
    assert replaced.status_code == 200
    # The same version, rebuilt, runs only after a restart: say so (Codex on PR #6522).
    assert replaced.json()["restart_required"] is True
    row = failed.get("/api/v1/plugins").json()["plugins"][0]
    assert row["pending"] == "update", row
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").status_code == 200
    assert restarted.get("/api/v1/plugins").json()["plugins"][0]["pending"] is None


def test_a_sideload_preview_needs_developer_mode_and_runs_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = LocalStore()
    src = module_plugin(sys_exit="import").write_dir(tmp_path / "src")
    client = _boot(tmp_path, store)
    off = client.post("/api/v1/plugins/sideload/preview", json={"path": str(src)})
    assert (off.status_code, off.json()["detail"]["code"]) == (403, "dev-mode-off")
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    shown = client.post("/api/v1/plugins/sideload/preview", json={"path": str(src)})
    assert shown.status_code == 200  # its plugin.py would sys.exit on import, so nothing ran
    digest = hashlib.sha256((src / MANIFEST_FILENAME).read_bytes()).hexdigest()
    assert shown.json() == {
        "plugin_id": "opendj.test-mod",
        "name": "Test Module",
        "version": "1.0.0",
        "channel": "stable",
        "permissions": ["net:lan"],
        "notice": None,
        "manifest_sha256": digest,
    }
    assert not plugins_dir(tmp_path).joinpath("opendj.test-mod").exists()


def test_an_uninstall_whose_files_cannot_be_removed_keeps_its_record(tmp_path: Path) -> None:
    """The record was dropped before the files, so a failed removal orphaned them (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    root = plugins_dir(tmp_path)
    receipts = root / "receipts" / "opendj.test-mod"
    moved = tmp_path / "receipts-elsewhere"
    receipts.rename(moved)
    symlink_or_skip(receipts, moved, target_is_directory=True)  # removal now refuses (unsafe-path)
    refused = client.delete("/api/v1/plugins/opendj.test-mod")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "unsafe-path")
    assert "opendj.test-mod" in load_state(root).plugins  # still recorded, so it can be retried
    receipts.unlink()
    moved.rename(receipts)
    assert client.delete("/api/v1/plugins/opendj.test-mod").status_code == 200  # control: the retry
    assert load_state(root).plugins == {}


def test_a_reinstall_whose_receipt_cannot_be_written_leaves_the_old_build_loading(tmp_path: Path) -> None:
    """The old copy was deleted before the receipt write, so its failure left a tampered install (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    store.publish("stable", [module_plugin(route="/pong")])  # same version, rebuilt
    client.get("/api/v1/plugins", params={"refresh": True})
    receipts = plugins_dir(tmp_path) / "receipts" / "opendj.test-mod"
    moved = tmp_path / "receipts-elsewhere"
    receipts.rename(moved)
    symlink_or_skip(receipts, moved, target_is_directory=True)  # the receipt write now refuses
    refused = _install(client)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "unsafe-path")
    receipts.unlink()
    moved.rename(receipts)
    restarted = _boot(tmp_path, store)
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == "loaded", row
    routes = plugins_dir(tmp_path) / "opendj.test-mod" / "1.0.0" / "python" / "apps" / "plugtest_mod" / "routes.py"
    assert '"/ping"' in routes.read_text()  # the old build, whole: it loaded above, so its receipt matches
    assert _install(client).status_code == 200  # control: with the receipt writable it replaces
    assert '"/pong"' in routes.read_text()
    assert _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]["load_status"] == "loaded"


def test_boot_puts_back_a_copy_an_interrupted_reinstall_left_aside(tmp_path: Path) -> None:
    """Recovery moved from every read to boot, so boot itself must run it (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    _boot(tmp_path, store).get("/api/v1/plugins", params={"refresh": True})
    assert _install(_boot(tmp_path, store)).status_code == 200
    root = plugins_dir(tmp_path)
    final = root / "opendj.test-mod" / "1.0.0"
    final.rename(root / ".staging" / "@".join((final.parent.name, f"{final.name}.previous")))  # died between renames
    restarted = _boot(tmp_path, store)
    assert final.is_dir()
    assert getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"].status == "loaded"


@pytest.mark.parametrize("change", ["update", "uninstall"])
def test_a_version_kept_while_running_is_removed_at_the_next_start(tmp_path: Path, change: str) -> None:
    """Versions kept because they were running stayed on disk for good (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    _boot(tmp_path, store).get("/api/v1/plugins", params={"refresh": True})
    assert _install(_boot(tmp_path, store)).status_code == 200
    running = _boot(tmp_path, store)  # 1.0.0 is resident now
    root = plugins_dir(tmp_path)
    old, old_receipt = root / "opendj.test-mod" / "1.0.0", root / "receipts" / "opendj.test-mod" / "1.0.0.index.json"
    if change == "update":
        store.publish("stable", [module_plugin(version="1.1.0")])
        running.get("/api/v1/plugins", params={"refresh": True})
        assert _install(running).status_code == 200
    else:
        assert running.delete("/api/v1/plugins/opendj.test-mod").status_code == 200
    assert old.is_dir() and old_receipt.is_file()  # still in use this session
    _boot(tmp_path, store)
    assert not old.exists() and not old_receipt.exists()
    if change == "update":  # control: the recorded version is kept and loads
        assert (root / "opendj.test-mod" / "1.1.0").is_dir()
        assert (root / "receipts" / "opendj.test-mod" / "1.1.0.index.json").is_file()
    else:
        assert not (root / "opendj.test-mod").exists() and not (root / "receipts" / "opendj.test-mod").exists()


@pytest.mark.parametrize("cache", ["kept", "deleted", "corrupt"])
def test_a_store_plugin_stays_off_when_its_channel_has_no_verified_catalog(tmp_path: Path, cache: str) -> None:
    """No cached catalog means no blocklist to clear it against, not an empty one (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    cached = plugins_dir(tmp_path) / "catalog" / "stable.cache.json"
    if cache == "deleted":
        cached.unlink()
    elif cache == "corrupt":
        cached.write_bytes(b"not json")
    store.offline = True
    restarted = _boot(tmp_path, store)
    outcome = getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"]
    expected = "loaded" if cache == "kept" else "no-catalog"  # control: a verified cache still loads
    assert outcome.status == expected, outcome
    assert restarted.get("/api/v1/plugtest/ping").status_code == (200 if cache == "kept" else 404)


@pytest.mark.parametrize("version", ["1.0.0", "1.1.0"])
def test_the_running_version_is_never_reinstalled_in_place(tmp_path: Path, version: str) -> None:
    """Rewriting the running plugin's folder breaks it until restart (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    running = _boot(tmp_path, store)
    assert running.get("/api/v1/plugtest/ping").status_code == 200
    store.publish("stable", [module_plugin(version=version)])
    running.get("/api/v1/plugins", params={"refresh": True})
    response = _install(running)
    if version == "1.0.0":
        assert response.status_code == 409 and response.json()["detail"]["code"] == "version-running"
    else:
        assert response.status_code == 200, response.json()  # control: a new version stages for next start
    assert running.get("/api/v1/plugtest/ping").status_code == 200
    assert _installed(tmp_path).is_dir()


def test_a_sideload_of_the_running_version_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    body = {"accept_permissions": ["net:lan"]}
    src = module_plugin().write_dir(tmp_path / "src")
    assert _sideload(_boot(tmp_path, store), {"path": str(src), **body}).status_code == 200
    running = _boot(tmp_path, store)
    refused = _sideload(running, {"path": str(src), **body})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "version-running"
    newer = module_plugin(version="1.0.1").write_dir(tmp_path / "src2")
    assert _sideload(running, {"path": str(newer), **body}).status_code == 200


@pytest.mark.parametrize("alias", [None, "opendj.alias-mod"])
def test_an_install_record_must_name_the_plugin_its_folder_holds(tmp_path: Path, alias: str | None) -> None:
    """A blocked plugin copied under an unblocked record must not run (Codex on PR #6522)."""
    store = LocalStore()
    store.publish(
        "stable",
        [module_plugin()],
        blocklist=[{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    root = plugins_dir(tmp_path)
    store.publish("stable", [module_plugin()])  # install it while unblocked
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    if alias is not None:
        shutil.copytree(_installed(tmp_path), _installed(tmp_path, alias))
        state = load_state(root)
        record = replace(state.plugins["opendj.test-mod"], plugin_id=alias)
        save_state(root, state.without("opendj.test-mod").with_plugin(record))
    store.publish(
        "stable",
        [module_plugin()],
        blocklist=[{"id": "opendj.test-mod", "versions": ["1.0.0"], "reason": "leaks the library"}],
    )
    client.get("/api/v1/plugins", params={"refresh": True})
    restarted = _boot(tmp_path, store)
    runtime = getattr(restarted.app.state, RUNTIME_STATE_ATTR)
    outcome = runtime.outcomes[alias or "opendj.test-mod"]
    expected = "blocked" if alias is None else "bad-manifest"  # control: the honest record is blocked
    assert outcome.status == expected, outcome
    assert restarted.get("/api/v1/plugtest/ping").status_code == 404


@pytest.mark.parametrize(
    ("kwargs", "status"),
    [
        ({"route_prefix": "/elsewhere"}, "failed"),
        ({"package": "shared"}, "conflict"),
        # a core folder without __init__.py is a namespace package with no origin (Codex on PR #6522)
        ({"package": "desktop"}, "conflict"),
        ({"package": "launcher"}, "conflict"),
        ({"prefix": "/taken", "package": "plugtest_h"}, "conflict"),
        # /taken/{name} is the core's /taken/{thing_id} under another name (Codex on PR #6522).
        ({"prefix": "/taken", "package": "plugtest_p", "route": "/x/{name}"}, "loaded"),
        ({"prefix": "/taken", "package": "plugtest_q", "route": "/{name}"}, "conflict"),
        # The store's own routes are reserved too, or a module could shadow them.
        ({"prefix": "/plugins", "package": "plugtest_s", "route": "/ui-slots"}, "conflict"),
        # Plugins mount before the store, so /plugins/{name} would swallow /plugins/ui-slots.
        ({"prefix": "/plugins", "package": "plugtest_t", "route": "/{name}"}, "conflict"),
        ({"prefix": "/plugins", "package": "plugtest_u", "route": "/{n:int}"}, "loaded"),  # control
        ({"requires": ["no_such_dependency_xyz"]}, "missing-dependency"),
        # SystemExit is a BaseException; it must not stop the engine (Codex on PR #6522).
        ({"sys_exit": "import", "package": "plugtest_e1"}, "failed"),
        ({"sys_exit": "register", "package": "plugtest_e2"}, "failed"),
    ],
)
def test_a_bad_module_is_reported_and_the_engine_still_boots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kwargs: dict, status: str
) -> None:
    import sys

    import apps.shared.paths

    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    client = _boot(tmp_path, store)
    src = module_plugin(**kwargs).write_dir(tmp_path / "src")
    assert _sideload(client, {"path": str(src), "accept_permissions": ["net:lan"]}).status_code == 200
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/health").json() == {"ok": "yes"}
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == status, row["load_detail"]
    assert restarted.get("/api/v1/taken/ping").json() == {"owner": "core"}
    # A plugin refused for a core package name leaves the core's own modules loaded.
    assert sys.modules["apps.shared.paths"] is apps.shared.paths


def test_control_the_same_sideload_with_a_valid_module_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin().write_dir(tmp_path / "src")
    _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").status_code == 200
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert (row["source"], row["load_status"]) == ("sideload", "loaded")


def test_a_sideload_does_not_load_once_developer_mode_is_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MDT_PLUGIN_DEV", "1")
    store = LocalStore()
    src = module_plugin().write_dir(tmp_path / "src")
    _sideload(_boot(tmp_path, store), {"path": str(src), "accept_permissions": ["net:lan"]})
    monkeypatch.delenv("MDT_PLUGIN_DEV")
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").status_code == 404
    assert restarted.get("/api/v1/plugins").json()["plugins"][0]["load_status"] == "dev-only"
    refused = _sideload(restarted, {"path": str(src), "accept_permissions": ["net:lan"]})
    assert refused.status_code == 403


def test_the_listing_and_its_verified_screenshots_reach_the_store_page(tmp_path: Path) -> None:
    store = LocalStore()
    plugin = module_plugin()
    store.publish("stable", [plugin])
    client = _boot(tmp_path, store)
    row = client.get("/api/v1/plugins", params={"refresh": True}).json()["plugins"][0]
    listing = row["listing"]
    assert (listing["problem"], listing["you_can"]) == (plugin.listing["problem"], plugin.listing["you_can"])
    (shot,) = listing["screenshots"]
    image = client.get(shot["url"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert image.content == next(iter(plugin.media.values()))

    unlisted = client.get(f"/api/v1/plugins/opendj.test-mod/media/{'0' * 64}")
    assert unlisted.json()["detail"]["code"] == "not-listed"
    # The host swaps the image after the index was signed: refused, not shown.
    path = plugin.listing["screenshots"][0]["path"]
    store.blobs[f"{BASE}/{path}"] = png_bytes(shade=250)
    for cached in (tmp_path / "plugins" / "catalog" / "media").glob("*"):
        cached.unlink()
    swapped = client.get(shot["url"])
    assert (swapped.status_code, swapped.json()["detail"]["code"]) == (502, "media-mismatch")
