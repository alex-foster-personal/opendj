"""Shared helpers for :mod:`apps.sync.usb.pioneer.differ` pure tests."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from apps.sync.usb.pioneer import differ

# --------------------------------------------------------------------------- #
# Snapshot construction helpers
# --------------------------------------------------------------------------- #


def _snap(
    *,
    path: str = "/x/exportLibrary.db",
    rows: dict[str, int] | None = None,
    playlists: tuple[str, ...] = (),
    error: str | None = None,
) -> differ.OneLibrarySchemaSnapshot:
    rows = rows or {}
    tables = tuple(differ.OneLibraryTableStats(table_name=n, row_count=c) for n, c in sorted(rows.items()))
    return differ.OneLibrarySchemaSnapshot(
        path=Path(path),
        tables=tables,
        playlist_names=playlists,
        error=error,
    )


@contextmanager
def _env_var(name: str, value: str) -> Iterator[None]:
    """Set a real environment variable for the block, then restore it.

    AGENTS.md forbids mocks/monkeypatching/fabricated application state in
    tests: the resolver's external-host override is a real, documented
    production configuration surface (``MUX_FIXTURE_HOST``), so driving it
    through the actual environment is the production configuration path,
    not a fake.
    """
    previous = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = previous
