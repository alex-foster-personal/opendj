"""PLUG-6522c / PLUG-6522d: the manifest parser refuses what the store must never ship.

Each refusal test has a control: the same manifest with the one offending
field fixed parses, so a test cannot pass because the base manifest was
already broken.

[if] a manifest breaks a store rule [then] parsing refuses it and names the rule, [else stop].
"""

from __future__ import annotations

import copy

import pytest

from apps.plugins.manifest import ManifestError, manifest_from_dict, semver_key
from tests.plugins.plugin_kit import (
    module_plugin,
    provider_plugin,
    restore_apps_path,  # noqa: F401  (autouse fixture)
)

pytestmark = [pytest.mark.requirement(r) for r in ("PLUG-6522c", "PLUG-6522d")]


def _base() -> dict:
    return copy.deepcopy(module_plugin().manifest)


def test_control_the_base_manifest_parses_and_round_trips() -> None:
    parsed = manifest_from_dict(_base())
    assert parsed.plugin_id == "opendj.test-mod"
    assert manifest_from_dict(parsed.to_wire()) == parsed


def test_third_party_python_is_refused() -> None:
    raw = _base()
    raw["trust"] = "third-party"
    with pytest.raises(ManifestError, match="data-only"):
        manifest_from_dict(raw)


def test_third_party_data_plugin_is_accepted() -> None:
    raw = _base()
    raw.update(trust="third-party", kind="data", files={"maps/x.json": "0" * 64})
    del raw["python"], raw["ui"]
    assert manifest_from_dict(raw).kind == "data"


@pytest.mark.parametrize(
    ("entry", "ok"), [("ui/index.js", True), ("index.js", False), ("python/apps/plugtest_mod/x.js", False)]
)
def test_a_ui_entry_must_be_under_the_served_folder(entry: str, ok: bool) -> None:
    """A root-level entry parsed and loaded, then the browser got 404 for it (Codex on PR #6522)."""
    raw = _base()
    raw["files"] = {**{k: v for k, v in raw["files"].items() if not k.startswith("ui/")}, entry: "0" * 64}
    raw["ui"]["entry"] = entry
    if ok:  # control
        ui = manifest_from_dict(raw).ui
        assert ui is not None and ui.entry == entry
    else:
        with pytest.raises(ManifestError, match="under ui/"):
            manifest_from_dict(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [("id", "opendj.test-mod\n"), ("version", "1.0.0\n"), ("prefix", "/plugtest\n")],
)
def test_a_value_with_a_trailing_newline_is_refused(key: str, value: str) -> None:
    """`$` matches before a final newline, so match() accepted these (Codex on PR #6522)."""
    raw = _base()
    if key == "prefix":
        raw["python"]["api_prefixes"] = [value]
    else:
        raw[key] = value
    with pytest.raises(ManifestError):
        manifest_from_dict(raw)
    assert manifest_from_dict(_base())  # control


def test_tier_three_is_never_distributable() -> None:
    raw = _base()
    raw.update(tier=3, channel="labs", notice="n")
    with pytest.raises(ManifestError, match="tier 3 never ships"):
        manifest_from_dict(raw)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        (
            {"tier": 2, "notice": "Fetches lyrics from a service whose terms may not allow this use."},
            "must be in the 'labs' channel",
        ),
        ({"tier": 2, "channel": "labs"}, "must carry a 'notice'"),
    ],
)
def test_tier_two_needs_labs_and_a_terms_notice(changes: dict, message: str) -> None:
    raw = _base()
    raw.update(changes)
    with pytest.raises(ManifestError, match=message):
        manifest_from_dict(raw)
    raw.update(tier=2, channel="labs", notice="Fetches lyrics from a service whose terms may not allow this use.")
    assert manifest_from_dict(raw).needs_terms_notice


@pytest.mark.parametrize("path", ["../escape.py", "/abs.py", "a/../b.py", "a\\b.py", "a//b.py"])
def test_paths_cannot_escape_the_plugin_directory(path: str) -> None:
    raw = _base()
    raw["files"][path] = "0" * 64
    with pytest.raises(ManifestError, match="file path"):
        manifest_from_dict(raw)


@pytest.mark.parametrize(
    ("first", "second", "message"),
    [
        ("ui/Foo.js", "ui/foo.js", "same file"),
        ("ui/caf\u00e9.js", "ui/cafe\u0301.js", "same file"),
        ("ui", "ui/index.js", "also a directory"),
        ("UI", "ui/index.js", "also a directory"),
        ("Opendj-Plugin.json", "ui/index.js", "same file"),
    ],
)
def test_paths_that_collide_on_a_supported_filesystem_are_refused(first: str, second: str, message: str) -> None:
    """Case aliases and file-versus-directory names broke install after signing (Codex on PR #6522)."""
    raw = _base()
    raw["files"][first] = "0" * 64
    raw["files"][second] = "1" * 64
    with pytest.raises(ManifestError, match=message):
        manifest_from_dict(raw)


@pytest.mark.parametrize(
    "path",
    [
        "ui/foo.js.",
        "ui/foo.js ",
        "ui./index.js",
        "ui/con.js",
        "ui/CON",
        "ui/nul.txt",
        "ui/com1.js",
        "lpt9/x.js",
        "ui/aux .js",
        "ui/a?.js",
        "ui/a|b.js",
        "ui/a<b.js",
        "ui/a\tb.js",
    ],
)
def test_paths_windows_cannot_store_as_written_are_refused(path: str) -> None:
    """Windows drops trailing dots and spaces and reserves device names (Codex on PR #6522)."""
    raw = _base()
    raw["files"][path] = "0" * 64
    with pytest.raises(ManifestError, match="file path"):
        manifest_from_dict(raw)


@pytest.mark.parametrize(
    ("path", "ok"),
    [
        ("ui/" + "a" * 97 + ".js", True),  # a 100-byte name: the limit itself
        ("ui/" + "a" * 98 + ".js", False),
        ("ui/" + "\u00e9" * 49 + ".js", False),  # 52 characters but 101 bytes: bytes are what count
        ("/".join(["ui"] + ["d" * 50] * 3) + "/x.js", True),  # a 160-byte path: the limit itself
        ("/".join(["ui"] + ["d" * 50] * 3) + "/xy.js", False),
    ],
)
def test_overlong_names_and_paths_are_refused(path: str, ok: bool) -> None:
    """An over-long name signs fine, then fails to install with ENAMETOOLONG (Codex on PR #6522)."""
    raw = _base()
    raw["files"][path] = "0" * 64
    if ok:
        manifest_from_dict(raw)
    else:
        with pytest.raises(ManifestError, match="longer than"):
            manifest_from_dict(raw)


@pytest.mark.parametrize("path", ["ui/console.js", "ui/con-tour.js", "ui/com10.js", "ui/.hidden.js", "ui/a.b.js"])
def test_names_that_only_resemble_windows_device_names_are_accepted(path: str) -> None:
    raw = _base()
    raw["files"][path] = "0" * 64
    manifest_from_dict(raw)


@pytest.mark.parametrize(
    ("plugin_id", "ok"),
    [
        ("con.plugin", False),
        ("aux.module", False),
        ("com1.tool", False),
        ("nul-x.y", True),
        ("console.plugin", True),
        ("opendj.con", True),
    ],
)
def test_plugin_ids_windows_reserves_as_devices_are_refused(plugin_id: str, ok: bool) -> None:
    """The id is a folder name; Windows reserves con.*, com1.* and the like (Codex on PR #6522)."""
    from apps.plugins.manifest import is_plugin_id

    raw = _base()
    raw["id"] = plugin_id
    if ok:  # control: names that only start the same way, or carry it later, are fine
        manifest_from_dict(raw)
    else:
        with pytest.raises(ManifestError, match="reserves for a device"):
            manifest_from_dict(raw)
    assert is_plugin_id(plugin_id) is ok


@pytest.mark.parametrize(("plugin_id", "ok"), [("state.json", False), ("state.jsonx", True), ("opendj.state", True)])
def test_the_state_file_name_is_not_a_plugin_id(plugin_id: str, ok: bool) -> None:
    """An install at <plugins>/state.json collides with the store's own state (Codex on PR #6522)."""
    from apps.plugins.manifest import is_plugin_id
    from apps.plugins.state import STATE_FILENAME

    assert STATE_FILENAME == "state.json"  # the case below is the real file name, not a copy of it
    raw = _base()
    raw["id"] = plugin_id
    if ok:  # control: ids that only resemble it are fine
        manifest_from_dict(raw)
    else:
        with pytest.raises(ManifestError, match="keeps for itself"):
            manifest_from_dict(raw)
    assert is_plugin_id(plugin_id) is ok


def test_distinct_paths_that_share_a_directory_are_accepted() -> None:
    raw = _base()
    raw["files"]["ui/a.js"] = "0" * 64
    raw["files"]["ui/ab.js"] = "1" * 64
    raw["files"]["uix/index.js"] = "2" * 64
    manifest_from_dict(raw)


def test_a_python_file_outside_every_declared_package_is_refused() -> None:
    raw = _base()
    raw["files"]["python/apps/shared/paths.py"] = "0" * 64
    with pytest.raises(ManifestError, match="outside every declared package"):
        manifest_from_dict(raw)


def test_register_must_live_inside_the_modules_own_packages() -> None:
    raw = _base()
    raw["python"]["register"] = "apps.shared.paths:register"
    with pytest.raises(ManifestError, match="not inside the module's own packages"):
        manifest_from_dict(raw)


@pytest.mark.parametrize("key", ["tpyo", "Id"])
def test_an_unknown_key_is_refused_by_name(key: str) -> None:
    raw = _base()
    raw[key] = 1
    with pytest.raises(ManifestError, match=key):
        manifest_from_dict(raw)


def test_a_bool_is_not_a_tier() -> None:
    raw = _base()
    raw["tier"] = False
    with pytest.raises(ManifestError, match="'tier' must be int"):
        manifest_from_dict(raw)


@pytest.mark.parametrize("key", ["version", "min_app_version"])
def test_a_version_the_strict_semver_parser_refuses_never_parses(key: str) -> None:
    """`1.0.0-01` matched the pattern but broke the store page later (Codex on PR #6522)."""
    raw = _base()
    raw[key] = "1.0.0-1"
    manifest_from_dict(raw)  # control: a numeric identifier without a leading zero
    raw[key] = "1.0.0-01"
    with pytest.raises(ManifestError, match="semver"):
        manifest_from_dict(raw)


def test_semver_orders_prereleases_below_releases() -> None:
    assert semver_key("1.0.0-beta.1") < semver_key("1.0.0") < semver_key("1.0.1") < semver_key("1.10.0")
    # Numeric pre-release identifiers compare as numbers (Codex on PR #6522).
    assert semver_key("1.0.0-alpha.2") < semver_key("1.0.0-alpha.10") < semver_key("1.0.0-beta")


@pytest.mark.parametrize(("length", "ok"), [(64, True), (65, False)])
def test_the_shared_id_check_caps_length_as_manifests_do(length: int, ok: bool) -> None:
    """A state file or blocklist could name a 65-character id no manifest may carry (Codex on PR #6522)."""
    from apps.plugins.manifest import is_plugin_id

    plugin_id = "opendj." + "a" * (length - len("opendj."))
    assert len(plugin_id) == length
    raw = _base()
    raw["id"] = plugin_id
    if ok:  # control: the longest id a manifest allows passes both
        manifest_from_dict(raw)
    else:
        with pytest.raises(ManifestError):
            manifest_from_dict(raw)
    assert is_plugin_id(plugin_id) is ok


@pytest.mark.parametrize(
    ("count", "length", "ok"),
    [
        (32, 64, True),  # the limits themselves
        (33, 64, False),  # one entry past the count
        (32, 65, False),  # one character past the length
    ],
)
def test_permissions_are_bounded_in_count_and_length(count: int, length: int, ok: bool) -> None:
    """The granted list is the state record's only unbounded field, so the manifest bounds it (PLUG-6522f)."""
    raw = _base()
    # Distinct entries of exact length; the index keeps every one of them unique.
    raw["permissions"] = [f"net:{i:02d}" + "a" * (length - len("net:00")) for i in range(count)]
    if ok:
        assert len(manifest_from_dict(raw).permissions) == count
    else:
        with pytest.raises(ManifestError, match="permissions"):
            manifest_from_dict(raw)


def test_a_provider_block_round_trips_through_the_manifest_parser() -> None:
    parsed = manifest_from_dict(provider_plugin().manifest)
    assert parsed.provider is not None and parsed.provider.capability_kind == "API"
    again = manifest_from_dict(parsed.to_wire())
    assert again == parsed
