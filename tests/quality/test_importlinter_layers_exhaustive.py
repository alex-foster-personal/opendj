"""The `.importlinter` layer contracts cover every package and carry no stale debt (#4600).

`shared-is-the-stable-core` and `webui-is-the-top-layer` were `forbidden` contracts over
package lists written in August, so every package added later went unchecked: apps.shared
imported apps.sync_hub, apps.database and apps.diagnostics, and five unlisted packages
imported the web UI, while all three contracts reported KEPT. Both are now
`discovered_layers` contracts (#9491): they name only their top and bottom layers and
take every other package under apps/ from disk, so no list can go stale.
These tests hold the same invariants with the standard library alone, so a pytest run
catches them before the gate does, and they add the one check import-linter does not make:
an ignore line naming a module that no longer exists.

Regression lines:
  - if either contract stops discovering its packages then broken (the August list goes stale again)
  - if a package under apps/ is missing from a contract's layers then broken
  - if a layer still spells the sibling packages by hand then broken
  - if a layer names a package that no longer exists then broken
  - if an ignore_imports line names a module that does not exist then broken (dead debt
    reads as an allowance nobody can remove; empty ignore_imports means debt is paid)
"""

from __future__ import annotations

import configparser
from pathlib import Path

import pytest

from scripts.arch_layers import build_layers, discover_packages

REPO = Path(__file__).resolve().parents[2]
LAYER_CONTRACTS = ("shared-is-the-stable-core", "webui-is-the-top-layer")


def _config() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(inline_comment_prefixes=None, comment_prefixes=(";", "#"))
    parser.read(REPO / ".importlinter", encoding="utf-8")
    return parser


def _section(contract: str) -> configparser.SectionProxy:
    return _config()[f"importlinter:contract:{contract}"]


def _lines(value: str) -> list[str]:
    return [line.strip() for line in value.strip().splitlines() if line.strip()]


def _packages() -> set[str]:
    return {path.parent.name for path in (REPO / "apps").glob("*/__init__.py")}


def _module_exists(dotted: str) -> bool:
    path = REPO.joinpath(*dotted.split("."))
    return path.with_suffix(".py").is_file() or (path / "__init__.py").is_file()


@pytest.mark.parametrize("contract", LAYER_CONTRACTS)
def test_the_contract_discovers_its_packages(contract: str) -> None:
    section = _section(contract)
    assert section["type"] == "discovered_layers"
    assert section["container"].strip() == "apps"
    assert "layers" not in section, "a hand-written layers list goes stale"


@pytest.mark.parametrize("contract", LAYER_CONTRACTS)
def test_the_layers_name_exactly_the_packages_under_apps(contract: str) -> None:
    packages = _packages()
    assert len(packages) > 40, f"control: expected the whole apps tree, found {len(packages)}"
    assert set(discover_packages(REPO / "apps")) == packages
    section = _section(contract)
    layers = build_layers(_lines(section.get("top", "")), _lines(section.get("bottom", "")), packages)
    named = [name for layer in layers for name in layer]
    assert len(named) == len(set(named)), "a package is named in two layers"
    assert set(named) == packages, {"missing": packages - set(named), "stale": set(named) - packages}


def test_no_contract_spells_the_siblings_by_hand() -> None:
    """Only the named top `engine_core : opendj_cli` may keep a `:` line."""
    lines = [line for line in (REPO / ".importlinter").read_text(encoding="utf-8").splitlines() if " : " in line]
    assert len(lines) <= 1, lines


@pytest.mark.parametrize("contract", LAYER_CONTRACTS)
def test_every_ignored_import_names_modules_that_exist(contract: str) -> None:
    """Empty ignore_imports means the contract's measured debt is paid."""
    lines = _lines(_section(contract).get("ignore_imports", ""))
    dead = [line for line in lines if not all(_module_exists(side.strip()) for side in line.split("->"))]
    assert not dead, dead


def test_a_missing_module_is_reported_missing() -> None:
    """Negative control for the existence check above."""
    assert _module_exists("apps.shared") and not _module_exists("apps.shared.zz_no_such_module")
