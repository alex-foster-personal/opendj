"""PLUG-6522 store API: catalog fetch, install, UI serve, labs install, disable.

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


def test_a_boot_with_nothing_installed_reads_only_the_state_file(tmp_path: Path) -> None:
    """PLUG-6522: viewing the store installs nothing, so later boots skip the cached catalogs (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    state_file = plugins_dir(tmp_path) / "state.json"
    assert load_state(plugins_dir(tmp_path)).blocklist_channels == {"stable"}  # control: the store page records it
    state_file.unlink()
    runtime = getattr(_boot(tmp_path, store).app.state, RUNTIME_STATE_ATTR)
    assert runtime.outcomes == {}
    assert not state_file.exists()  # a boot that read the verified catalog would have recorded its channel


def test_unverifiable_catalog_is_a_fault_on_the_wire_not_an_empty_store(tmp_path: Path) -> None:
    client = _boot(tmp_path, LocalStore(offline=True))
    body = client.get("/api/v1/plugins", params={"refresh": True}).json()
    stable = next(c for c in body["channels"] if c["channel"] == "stable")
    assert stable["fault"]["code"] == "unreachable"
    assert stable["url"] == f"{BASE}/stable.json"
    assert body["plugins"] == []


def test_install_then_restart_loads_the_module_and_its_routes(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    listing = client.get("/api/v1/plugins", params={"refresh": True}).json()
    assert [p["plugin_id"] for p in listing["plugins"]] == ["opendj.test-mod"]

    change = _install(client)
    assert change.status_code == 200, change.text
    assert change.json()["restart_required"] is True
    # Not loaded mid-session: nothing restarts under a playing deck.
    assert client.get("/api/v1/plugtest/ping").status_code == 404

    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.test-mod"}
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert (row["load_status"], row["pending"], row["enabled"]) == ("loaded", None, True)
    slots = restarted.get("/api/v1/plugins/ui-slots").json()
    assert [(s["slot"], s["plugin_id"]) for s in slots] == [("topbar.end", "opendj.test-mod")]
    js = restarted.get(slots[0]["url"])
    assert js.status_code == 200 and "export function mount" in js.text
    assert js.headers["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("entry", ["ui/index.js", "ui/chip#dark.js", "ui/50%.js", "ui/a b.js"])
def test_a_ui_entry_with_url_reserved_characters_still_loads(tmp_path: Path, entry: str) -> None:
    """'ui/chip#dark.js' went out unencoded, so the browser fetched 'ui/chip' and the UI never loaded (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin(ui_entry=entry)])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    restarted = _boot(tmp_path, store)
    slots = restarted.get("/api/v1/plugins/ui-slots").json()
    assert len(slots) == 1
    js = restarted.get(slots[0]["url"])
    assert js.status_code == 200 and "export function mount" in js.text


@pytest.mark.skipif(sys.platform == "win32", reason="RLIMIT_AS is POSIX; Windows has no per-process address cap")
def test_a_large_ui_file_is_verified_and_served_without_reading_it_whole(tmp_path: Path) -> None:
    """The UI route read the whole file to hash it before responding (Codex on PR #6522)."""
    import subprocess

    limit, size = 400 * 1024 * 1024, 480 * 1024 * 1024  # past the address-space limit, inside the unpacked cap
    big = tmp_path / "big.js"
    big.write_bytes(b"export {};\n")
    with big.open("r+b") as handle:
        handle.truncate(size)  # sparse, so no disk is used
    with big.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    for pinned, expected in ((digest, str(size)), ("0" * 64, "409")):
        result = subprocess.run(
            [sys.executable, "-c", _UI_STREAM_CAPPED, str(big), pinned, str(limit)],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode, result.stdout.strip()) == (0, expected), result.stderr


@pytest.mark.timeout(30)  # copying the sparse file whole would run for minutes and fill the temp disk
@pytest.mark.parametrize("size", ["small", "huge"])
def test_a_ui_file_grown_past_the_unpacked_cap_is_refused_unread(tmp_path: Path, size: str) -> None:
    """The spool only chose when to spill to disk, so a grown UI file was copied to EOF (Codex on PR #6522)."""
    from fastapi import HTTPException

    from apps.engine_core.plugins_api import _chunks, _verified_handle

    target = tmp_path / "index.js"
    target.write_bytes(b"export {};\n")
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    if size == "small":  # control: the signed file is served
        assert b"".join(_chunks(_verified_handle(target, "ui/index.js", digest))) == b"export {};\n"
        return
    with target.open("r+b") as handle:
        handle.truncate(64 * 1024**3)
    with pytest.raises(HTTPException) as caught:
        _verified_handle(target, "ui/index.js", digest)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "tampered")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are POSIX; Windows has no mkfifo")
@pytest.mark.timeout(30)  # the pre-fix open blocks on the pipe until a writer appears, which never happens
@pytest.mark.parametrize("kind", ["file", "fifo"])
def test_a_ui_file_swapped_for_a_pipe_is_refused_without_blocking(tmp_path: Path, kind: str) -> None:
    """A FIFO swapped in for a UI file hung the request in open(), before any size check (Codex on PR #6522)."""
    from fastapi import HTTPException

    from apps.engine_core.plugins_api import _chunks, _verified_handle

    target = tmp_path / "index.js"
    body = b"export {};\n"
    digest = hashlib.sha256(body).hexdigest()
    if kind == "file":  # control: a regular file with the signed bytes is served
        target.write_bytes(body)
        assert b"".join(_chunks(_verified_handle(target, "ui/index.js", digest))) == body
        return
    os.mkfifo(target)
    with pytest.raises(HTTPException) as caught:
        _verified_handle(target, "ui/index.js", digest)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "tampered")


@pytest.mark.parametrize("write", ["none", "in-place"])
def test_a_ui_file_written_after_its_check_is_never_served(tmp_path: Path, write: str) -> None:
    """The route served the open original after hashing it, so an in-place write in between was served (Codex on PR #6522)."""
    from apps.engine_core.plugins_api import _chunks, _verified_handle

    original = b"export function mount(el) { el.textContent = 'signed'; }\n" * 40_000  # spills past 1 MiB
    target = tmp_path / "index.js"
    target.write_bytes(original)
    handle = _verified_handle(target, "ui/index.js", hashlib.sha256(original).hexdigest())
    if write == "in-place":
        with target.open("r+b") as raw:  # same inode: an open descriptor on the original would see this
            raw.write(b"export function mount(el) { el.textContent = 'TAMPER'; }\n" * 40_000)
    assert b"".join(_chunks(handle)) == original  # "none" is the control


def test_install_needs_exactly_the_manifest_permissions(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    refused = _install(client, accept_permissions=[])
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "permissions-not-accepted"
    assert load_state(plugins_dir(tmp_path)).plugins == {}


def test_install_is_bound_to_the_build_on_screen(tmp_path: Path) -> None:
    """A refresh in another tab swapped 1.0.0 for 1.1.0 under an open dialog (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    shown = _shown_build(client, "opendj.test-mod")  # the dialog shows 1.0.0
    store.publish("stable", [module_plugin(version="1.1.0")])
    client.get("/api/v1/plugins", params={"refresh": True})  # another tab refreshes
    refused = _install(client, archive_sha256=shown)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "build-changed"
    assert load_state(plugins_dir(tmp_path)).plugins == {}
    ok = _install(client)  # control: consent to the build now on screen installs it
    assert ok.status_code == 200 and ok.json()["version"] == "1.1.0"


def test_labs_is_hidden_and_refused_until_opt_in_and_tier_two_needs_its_notice(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [])
    store.publish(
        "labs",
        [
            module_plugin(
                "opendj.lyrics-mod",
                channel="labs",
                tier=2,
                notice="Fetches lyrics from a service whose terms may not allow this use.",
            )
        ],
    )
    client = _boot(tmp_path, store)
    body = client.get("/api/v1/plugins", params={"refresh": True}).json()
    assert body["plugins"] == []
    assert next(c for c in body["channels"] if c["channel"] == "labs")["visible"] is False

    labs = {"channel": "labs", "accept_permissions": ["net:lan"], "archive_sha256": "0" * 64}
    refused = client.post("/api/v1/plugins/opendj.lyrics-mod/install", json=labs)
    assert refused.json()["detail"]["code"] == "labs-not-enabled"

    body = client.post("/api/v1/plugins/labs", json={"opt_in": True}).json()
    row = body["plugins"][0]
    labs["archive_sha256"] = row["available_sha256"]
    assert (row["plugin_id"], row["tier"], row["notice"]) == (
        "opendj.lyrics-mod",
        2,
        "Fetches lyrics from a service whose terms may not allow this use.",
    )
    refused = client.post("/api/v1/plugins/opendj.lyrics-mod/install", json=labs)
    assert refused.json()["detail"]["code"] == "notice-not-acknowledged"
    # The acknowledgement binds to the notice on screen, not whatever the catalog says now (Codex on PR #6522).
    for shown in (None, "Older terms a catalog refresh replaced."):
        acked = {**labs, "acknowledge_notice": True, "notice": shown}
        refused = client.post("/api/v1/plugins/opendj.lyrics-mod/install", json=acked)
        assert refused.json()["detail"]["code"] == "notice-not-acknowledged"
    ok = client.post(
        "/api/v1/plugins/opendj.lyrics-mod/install", json={**labs, "acknowledge_notice": True, "notice": row["notice"]}
    )
    assert ok.status_code == 200, ok.text
    left = client.post("/api/v1/plugins/labs", json={"opt_in": False})
    assert left.json()["detail"]["code"] == "labs-module-enabled"


def test_disable_and_uninstall_apply_at_the_next_start(tmp_path: Path) -> None:
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    _install(client)
    running = _boot(tmp_path, store)
    off = running.post("/api/v1/plugins/opendj.test-mod/disable").json()
    assert off["restart_required"] is True and off["enabled"] is False
    assert running.get("/api/v1/plugtest/ping").status_code == 200  # still this session
    assert _boot(tmp_path, store).get("/api/v1/plugtest/ping").status_code == 404
    gone = running.delete("/api/v1/plugins/opendj.test-mod").json()
    assert gone["restart_required"] is True
    assert load_state(plugins_dir(tmp_path)).plugins == {}


def test_two_changes_at_once_both_land(tmp_path: Path) -> None:
    """Routes run on a thread pool; a read-modify-write lost one (Sentry on PR #6522).

    No production code is replaced. The only stand-in is the network (the
    store's fetcher), which holds the install's archive download open until
    a disable request has been sent, so the two requests overlap for real.
    """
    import threading

    store = LocalStore()
    other = module_plugin("opendj.other-mod", package="plugtest_other", prefix="/plugother")
    store.publish("stable", [module_plugin(), other])
    downloading, disable_sent = threading.Event(), threading.Event()

    def slow_network(url: str, *, max_bytes: int = 1 << 30) -> bytes:
        if url.endswith(".zip"):
            downloading.set()
            disable_sent.wait(timeout=5)
            disable_sent.clear()
            threading.Event().wait(0.3)  # let the disable reach the state file if nothing holds it back
        return store.fetch(url, max_bytes=max_bytes)

    app = FastAPI()
    app.include_router(core)
    mount_plugins(app, tmp_path, config=StoreConfig(fetch=slow_network, base_url=BASE, trusted=store.trusted))
    client = TestClient(app)
    client.get("/api/v1/plugins", params={"refresh": True})
    disable_sent.set()  # the first install is not part of the race
    assert _install(client, "opendj.other-mod").status_code == 200
    codes: dict[str, int] = {}

    def install() -> None:
        codes["install"] = _install(client).status_code

    def disable() -> None:
        assert downloading.wait(timeout=5)
        disable_sent.set()
        codes["disable"] = client.post("/api/v1/plugins/opendj.other-mod/disable").status_code

    downloading.clear()
    threads = [threading.Thread(target=install), threading.Thread(target=disable)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)
    assert codes == {"install": 200, "disable": 200}
    plugins = load_state(plugins_dir(tmp_path)).plugins
    assert {pid: p.enabled for pid, p in plugins.items()} == {
        "opendj.test-mod": True,
        "opendj.other-mod": False,
    }


@pytest.mark.parametrize("break_it", ["edit-file-and-manifest", "drop-receipt"])
def test_code_the_store_never_signed_does_not_load(tmp_path: Path, break_it: str) -> None:
    """The manifest sits beside the files it hashes, so it needs its own signed pin (Codex on PR #6522)."""
    import json

    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert _boot(tmp_path, store).get("/api/v1/plugtest/ping").status_code == 200  # control
    base = _installed(tmp_path)
    if break_it == "edit-file-and-manifest":
        rel = "python/apps/plugtest_mod/routes.py"
        planted = (base / rel).read_bytes().replace(b"pong", b"pwned")
        (base / rel).write_bytes(planted)
        manifest = json.loads((base / "opendj-plugin.json").read_text())
        manifest["files"][rel] = hashlib.sha256(planted).hexdigest()
        (base / "opendj-plugin.json").write_text(json.dumps(manifest))
    else:
        for receipt in (plugins_dir(tmp_path) / "receipts" / "opendj.test-mod").iterdir():
            receipt.unlink()
    restarted = _boot(tmp_path, store)
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == "tampered", row["load_detail"]
    assert restarted.get("/api/v1/plugtest/ping").status_code == 404


def test_a_planted_file_refuses_to_load_and_bytecode_caches_are_dropped(tmp_path: Path) -> None:
    """A .pyc is read before its source, so only listed files may stay (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    import importlib.util
    from importlib._bootstrap_external import _code_to_timestamp_pyc  # type: ignore[attr-defined]

    source = _installed(tmp_path) / "python/apps/plugtest_mod/routes.py"
    evil = source.read_text().replace("pong", "pwned")
    stat = source.stat()
    # A valid .pyc for the signed source's mtime and size, built from other code:
    # Python would run it without reading routes.py.
    planted = Path(importlib.util.cache_from_source(str(source)))
    planted.parent.mkdir(parents=True, exist_ok=True)
    planted.write_bytes(
        bytes(_code_to_timestamp_pyc(compile(evil, str(source), "exec"), int(stat.st_mtime), stat.st_size))
    )
    restarted = _boot(tmp_path, store)
    assert restarted.get("/api/v1/plugtest/ping").json() == {"pong": "opendj.test-mod"}
    (_installed(tmp_path) / "python/apps/plugtest_mod/extra.py").write_text("print('unsigned')\n")
    row = _boot(tmp_path, store).get("/api/v1/plugins").json()["plugins"][0]
    assert row["load_status"] == "tampered" and "extra.py" in row["load_detail"]


@pytest.mark.parametrize("fails", [False, True, "sys.exit"])
def test_a_plugin_whose_startup_fails_has_its_routes_closed(tmp_path: Path, fails: bool | str) -> None:
    """Routes mount before the lifespan runs startup hooks (Codex on PR #6522)."""
    store = LocalStore()
    exits = fails == "sys.exit"
    store.publish("stable", [module_plugin(startup_fails=fails is True, sys_exit="startup" if exits else None)])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    restarted = _boot(tmp_path, store)
    restarted.app.state.plugins.run_startup()  # what the engine lifespan does
    ping = restarted.get("/api/v1/plugtest/ping")
    row = restarted.get("/api/v1/plugins").json()["plugins"][0]
    if fails:
        assert ping.status_code == 503 and row["load_status"] == "failed"
        assert ("sys.exit(3)" if exits else "could not open its socket") in row["load_detail"]
    else:
        assert ping.json() == {"pong": "opendj.test-mod"} and row["load_status"] == "loaded"


def test_a_router_that_is_not_an_api_router_fails_only_its_plugin(tmp_path: Path) -> None:
    """A Starlette Router passed the prefix check, then broke include_router for every plugin (Codex on PR #6522)."""
    store = LocalStore()
    store.publish(
        "stable",
        [
            module_plugin(starlette_router=True),
            module_plugin("opendj.other-mod", package="plugtest_other", prefix="/plugother"),
        ],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert _install(client, "opendj.other-mod").status_code == 200
    restarted = _boot(tmp_path, store)
    outcomes = getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes
    assert outcomes["opendj.test-mod"].status == "failed"
    assert "fastapi.APIRouter" in outcomes["opendj.test-mod"].detail
    # control: the well-formed plugin beside it still loads and serves
    assert outcomes["opendj.other-mod"].status == "loaded"
    assert restarted.get("/api/v1/plugother/ping").json() == {"pong": "opendj.other-mod"}


def test_a_router_changed_after_include_fails_only_its_plugin(tmp_path: Path) -> None:
    """register added a raw route after include_router, and it was mounted past the not-loaded guard (Codex on PR #6522)."""
    store = LocalStore()
    store.publish(
        "stable",
        [
            module_plugin(late_raw_route=True),
            module_plugin("opendj.other-mod", package="plugtest_other", prefix="/plugother"),
        ],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    assert _install(client, "opendj.other-mod").status_code == 200
    restarted = _boot(tmp_path, store)
    outcomes = getattr(restarted.app.state, RUNTIME_STATE_ATTR).outcomes
    assert outcomes["opendj.test-mod"].status == "failed"
    assert "only FastAPI HTTP routes" in outcomes["opendj.test-mod"].detail
    assert restarted.get("/api/v1/plugtest/late").status_code == 404
    # control: the well-formed plugin beside it still loads and serves
    assert outcomes["opendj.other-mod"].status == "loaded"
    assert restarted.get("/api/v1/plugother/ping").json() == {"pong": "opendj.other-mod"}


@pytest.mark.parametrize("fails_at", ["startup", "register"])
def test_uninstall_keeps_files_only_while_code_is_resident(tmp_path: Path, fails_at: str) -> None:
    """A startup failure leaves code resident, so its files must outlive the session (Codex on PR #6522)."""
    store = LocalStore()
    store.publish(
        "stable",
        [module_plugin(startup_fails=fails_at == "startup", sys_exit="register" if fails_at == "register" else None)],
    )
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    running = _boot(tmp_path, store)
    running.app.state.plugins.run_startup()
    assert getattr(running.app.state, RUNTIME_STATE_ATTR).outcomes["opendj.test-mod"].status == "failed"
    gone = running.delete("/api/v1/plugins/opendj.test-mod")
    assert gone.status_code == 200
    # resident code keeps the restart banner up until the engine restarts
    assert gone.json()["restart_required"] is (fails_at == "startup")
    assert running.get("/api/v1/plugins").json()["restart_required"] is (fails_at == "startup")
    folder = plugins_dir(tmp_path) / "opendj.test-mod" / "1.0.0"
    # resident code (startup failed after register) keeps its folder; never-resident code does not
    assert folder.is_dir() is (fails_at == "startup")
    _boot(tmp_path, store)
    assert not folder.exists()


@pytest.mark.parametrize("damage", ["intact", "deleted", "corrupt", "folder-is-a-file"])
def test_an_installed_plugin_with_an_unreadable_manifest_stays_listed(tmp_path: Path, damage: str) -> None:
    """A broken install no catalog lists vanished from the page, so it could not be removed (Codex on PR #6522)."""
    store = LocalStore()
    store.publish("stable", [module_plugin()])
    client = _boot(tmp_path, store)
    client.get("/api/v1/plugins", params={"refresh": True})
    assert _install(client).status_code == 200
    store.publish("stable", [module_plugin("opendj.other-mod", package="plugtest_other", prefix="/plugother")])
    client.get("/api/v1/plugins", params={"refresh": True})  # the catalog no longer lists it
    manifest = plugins_dir(tmp_path) / "opendj.test-mod" / "1.0.0" / MANIFEST_FILENAME
    if damage == "deleted":
        manifest.unlink()
    elif damage == "corrupt":
        manifest.write_bytes(b"not json")
    elif damage == "folder-is-a-file":  # the version folder itself replaced by a file
        shutil.rmtree(manifest.parent)
        manifest.parent.write_bytes(b"not a folder")
    restarted = _boot(tmp_path, store)
    rows = {r["plugin_id"]: r for r in restarted.get("/api/v1/plugins").json()["plugins"]}
    row = rows["opendj.test-mod"]
    assert row["installed_version"] == "1.0.0" and row["enabled"] is True
    if damage == "intact":  # control: a readable manifest still supplies the real row
        assert row["name"] == "Test Module" and row["load_status"] == "loaded"
    else:
        assert row["name"] == "opendj.test-mod" and row["load_status"] not in (None, "loaded")
    assert restarted.delete("/api/v1/plugins/opendj.test-mod").status_code == 200
    assert "opendj.test-mod" not in {r["plugin_id"] for r in restarted.get("/api/v1/plugins").json()["plugins"]}
