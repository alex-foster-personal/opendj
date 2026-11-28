"""Layer rule over the packages found on disk, for the `discovered_layers` contract type.

`.importlinter` used to spell every package under apps/ on one `:` line per layer
contract, so each new package edited two contract lines (issue #9491). A
`discovered_layers` contract names only its `top` and `bottom` layers; every other
child package of the container found on disk is the middle layer, whose members may
import each other (the `:` of a `layers` contract). A lower layer importing a higher
one is a violation. Pure logic, no import-linter: `scripts.arch_layers_contract` feeds it
the graph's import pairs and the main test suite covers it directly.

An edge is judged at package level: an indirect chain from a lower to a higher layer
always holds one direct upward package edge, so checking direct edges is enough.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path


def discover_packages(container_dir: Path) -> list[str]:
    """Every child package (a directory with an `__init__.py`) of the container, sorted."""
    return sorted(path.parent.name for path in container_dir.glob("*/__init__.py"))


def _names(layer: str) -> list[str]:
    if "|" in layer:
        raise ValueError(f"discovered_layers: independent siblings (|) are not supported: {layer!r}")
    return [name.strip() for name in layer.split(":") if name.strip()]


def build_layers(top: list[str], bottom: list[str], packages: Iterable[str]) -> list[list[str]]:
    """The layers highest first: `top`, then every other package, then `bottom`."""
    named = [_names(layer) for layer in [*top, *bottom]]
    flat = [name for layer in named for name in layer]
    on_disk = set(packages)
    missing = sorted(set(flat) - on_disk)
    if missing:
        raise ValueError(f"discovered_layers: named packages not found on disk: {missing}")
    if len(flat) != len(set(flat)):
        raise ValueError(f"discovered_layers: a package is named in two layers: {flat}")
    middle = sorted(on_disk - set(flat))
    return [*named[: len(top)], middle, *named[len(top) :]]


def layer_violations(
    pairs: Iterable[tuple[str, str]], container: str, top: list[str], bottom: list[str], packages: Iterable[str]
) -> list[tuple[str, str]]:
    """The (importer, imported) module pairs where a lower layer imports a higher one."""
    rank = {name: index for index, layer in enumerate(build_layers(top, bottom, packages)) for name in layer}
    prefix = f"{container}."

    def package(module: str) -> str | None:
        return module[len(prefix) :].split(".", 1)[0] if module.startswith(prefix) else None

    found = set()
    for importer, imported in pairs:
        low, high = package(importer), package(imported)
        if low in rank and high in rank and rank[low] > rank[high]:
            found.add((importer, imported))
    return sorted(found)
