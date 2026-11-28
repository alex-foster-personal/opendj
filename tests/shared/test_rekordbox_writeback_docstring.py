"""Module docstring surface table must match :data:`WRITE_SURFACES` exactly.

[if] WRITE_SURFACES changes [then] the docstring table matches it exactly, [else stop].

The inventory tuple is authoritative; the docstring table is what a reader sees
first. Both must list the same ``surface_id`` values and mark deliberate
``gated=False`` exceptions with ``[UNGATED]``.

Regression lines:
  - if a ``WriteSurface`` is missing from the docstring table then broken
  - if the docstring table names an id that is not in the tuple then broken
  - if an ungated surface's row lacks ``[UNGATED]`` then broken
  - if a gated surface's row carries ``[UNGATED]`` then broken
"""

from __future__ import annotations

import re
from importlib import import_module

import pytest

from apps.shared import rekordbox_writeback as rwb

pytestmark = pytest.mark.requirement("SYNC-ONEWAY-01")

_SURFACE_ID = re.compile(r"^\s{2}((?:http|module)\.[\w.-]+)(?:\s+(.*))?$")


def _docstring_surface_table(doc: str) -> dict[str, str]:
    """Parse the surface-id column and full row text from the module docstring."""
    start = doc.find("  surface_id")
    if start < 0:
        msg = "module docstring has no surface table header"
        raise AssertionError(msg)
    end = doc.find("\nThe USB sub-modules", start)
    if end < 0:
        msg = "module docstring surface table has no end marker"
        raise AssertionError(msg)
    block = doc[start:end]

    rows: dict[str, str] = {}
    current_id: str | None = None
    current_parts: list[str] = []

    for line in block.splitlines()[2:]:  # skip header and rule line
        match = _SURFACE_ID.match(line)
        if match:
            if current_id is not None:
                rows[current_id] = "\n".join(current_parts)
            current_id = match.group(1)
            current_parts = [line.rstrip()]
            continue
        if current_id is not None and line.strip():
            current_parts.append(line.rstrip())

    if current_id is not None:
        rows[current_id] = "\n".join(current_parts)

    return rows


def _table_surface_ids(doc: str) -> set[str]:
    return set(_docstring_surface_table(doc))


def test_docstring_table_matches_write_surfaces() -> None:
    """[if] the module docstring is read [then] its table ids equal the tuple, [else stop]."""
    doc = import_module("apps.shared.rekordbox_writeback").__doc__
    assert doc is not None

    tuple_ids = {surface.surface_id for surface in rwb.WRITE_SURFACES}
    table_ids = _table_surface_ids(doc)

    missing = sorted(tuple_ids - table_ids)
    if missing:
        ids = ", ".join(missing)
        pytest.fail(f"WRITE_SURFACES ids missing from docstring table: {ids}")

    extra = sorted(table_ids - tuple_ids)
    if extra:
        ids = ", ".join(extra)
        pytest.fail(f"docstring table ids not in WRITE_SURFACES: {ids}")


def test_docstring_ungated_rows_are_marked() -> None:
    """[if] a surface is ungated [then] its row is ``[UNGATED]``, gated rows are not, [else stop]."""
    doc = import_module("apps.shared.rekordbox_writeback").__doc__
    assert doc is not None
    rows = _docstring_surface_table(doc)

    for surface in rwb.WRITE_SURFACES:
        row = rows.get(surface.surface_id)
        assert row is not None, f"missing row for {surface.surface_id}"
        marked = "[UNGATED]" in row
        if surface.gated:
            assert not marked, f"gated surface {surface.surface_id} row must not be [UNGATED]"
        else:
            assert marked, f"ungated surface {surface.surface_id} row must carry [UNGATED]"
