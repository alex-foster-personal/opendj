"""import-linter adapter for the layer contracts over discovered packages (issue #9491).

Registered in `.importlinter` as contract type `discovered_layers`. All the logic is in
`scripts.arch_layers`, which the main test suite covers without import-linter; this file
only reads the graph and prints what the pure function returns. It runs inside the
throwaway environment `ops/quality/requirements.txt` pins, so it imports nothing beyond
import-linter, grimp and the standard library.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

from grimp import ImportGraph
from importlinter.application import output
from importlinter.domain import fields
from importlinter.domain.contract import Contract, ContractCheck

from scripts.arch_layers import discover_packages, layer_violations

REPO = Path(__file__).resolve().parents[1]


class DiscoveredLayersContract(Contract):
    container = fields.StringField()
    top = fields.ListField(subfield=fields.StringField(), required=False)
    bottom = fields.ListField(subfield=fields.StringField(), required=False)

    def check(self, graph: ImportGraph, verbose: bool) -> ContractCheck:  # noqa: ARG002 (import-linter API)
        # import-linter replaces each field with its parsed value before check() runs.
        container = cast("str", self.container)
        top = cast("list[str] | None", self.top) or []
        bottom = cast("list[str] | None", self.bottom) or []
        packages = discover_packages(REPO / container)
        if not packages:
            raise ValueError(f"discovered_layers: no packages found under {container}/")
        pairs = [
            (importer, imported)
            for importer in graph.modules
            if importer.startswith(f"{container}.")
            for imported in graph.find_modules_directly_imported_by(importer)
        ]
        details = []
        for importer, imported in layer_violations(pairs, container, top, bottom, packages):
            found = graph.get_import_details(importer=importer, imported=imported)
            details.append({"text": f"{importer} -> {imported}", "lines": sorted({d["line_number"] for d in found})})
        return ContractCheck(kept=not details, metadata={"violations": details, "checked": len(packages)})

    def render_broken_contract(self, check: ContractCheck) -> None:
        for item in check.metadata["violations"]:
            where = ", ".join(f"l.{n}" for n in item["lines"]) or "line unknown"
            output.print_error(f"-   {item['text']} ({where})", bold=False)
        output.new_line()
