"""The `discovered_layers` rule (scripts/arch_layers.py, issue #9491) on planted graphs.

Regression lines:
  - if a planted apps.shared -> apps.<sibling> edge passes then broken
  - if a planted apps.<sibling> -> apps.webui edge passes then broken
  - if siblings in the discovered middle layer may not import each other then broken
  - if a package created on disk is not picked up with no config edit then broken
  - if discovery skips a package, or a top package lands in the middle layer, then broken
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.arch_layers import build_layers, discover_packages, layer_violations

PACKAGES = ["autodj", "engine_core", "opendj_cli", "shared", "stems", "transition_score", "webui"]
WEBUI_TOP = ["engine_core : opendj_cli", "webui", "transition_score"]


def _shared(pairs: list[tuple[str, str]], packages: list[str] = PACKAGES) -> list[tuple[str, str]]:
    return layer_violations(pairs, "apps", [], ["shared"], packages)


def _webui(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return layer_violations(pairs, "apps", WEBUI_TOP, [], PACKAGES)


def test_shared_importing_a_sibling_is_a_violation() -> None:
    edge = ("apps.shared.config", "apps.stems.job")
    assert _shared([edge]) == [edge]


def test_a_sibling_importing_shared_is_kept() -> None:
    assert _shared([("apps.stems.job", "apps.shared.config")]) == []


def test_a_sibling_importing_the_web_ui_is_a_violation() -> None:
    edge = ("apps.stems.job", "apps.webui.server.app")
    assert _webui([edge]) == [edge]


def test_the_web_ui_importing_a_sibling_is_kept() -> None:
    assert _webui([("apps.webui.server.app", "apps.stems.job"), ("apps.engine_core.main", "apps.webui")]) == []


def test_siblings_in_one_layer_may_import_each_other() -> None:
    """The `:` of a layers contract: neither direction is a violation."""
    pairs = [("apps.stems.job", "apps.autodj.plan"), ("apps.autodj.plan", "apps.stems.job")]
    assert _shared(pairs) == []
    assert (
        _webui([*pairs, ("apps.engine_core.a", "apps.opendj_cli.b"), ("apps.opendj_cli.b", "apps.engine_core.a")]) == []
    )


def test_a_top_package_never_lands_in_the_middle_layer() -> None:
    layers = build_layers(WEBUI_TOP, [], PACKAGES)
    assert layers == [["engine_core", "opendj_cli"], ["webui"], ["transition_score"], ["autodj", "shared", "stems"]]
    edge = ("apps.stems.job", "apps.engine_core.main")
    assert _webui([edge]) == [edge]


def test_a_package_created_on_disk_is_checked_with_no_config_edit(tmp_path: Path) -> None:
    for name in [*PACKAGES, "brand_new"]:
        (tmp_path / name).mkdir()
        (tmp_path / name / "__init__.py").write_text("")
    (tmp_path / "not_a_package").mkdir()
    packages = discover_packages(tmp_path)
    assert packages == sorted([*PACKAGES, "brand_new"])
    edge = ("apps.shared.x", "apps.brand_new.y")
    assert _shared([edge], packages) == [edge]


def test_a_package_discovery_skipped_goes_unchecked() -> None:
    """Negative control: the rule only sees packages it was given, so discovery must be whole."""
    assert _shared([("apps.shared.x", "apps.stems.y")], [p for p in PACKAGES if p != "stems"]) == []


def test_a_named_package_missing_from_disk_is_an_error() -> None:
    with pytest.raises(ValueError, match="not found on disk"):
        build_layers(["no_such_package"], [], PACKAGES)


def test_modules_outside_the_container_are_ignored() -> None:
    assert _shared([("apps.shared.x", "scripts.tool"), ("scripts.tool", "apps.webui")]) == []
