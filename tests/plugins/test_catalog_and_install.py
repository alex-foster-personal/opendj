"""PLUG-6522b / PLUG-6522f: only signed catalogs are believed; archives must match them.

[if] an index is unsigned, mis-signed or an archive differs from its signed entry [then] nothing installs, [else stop].

Public entry point: re-exports symbols other modules import.
"""

from __future__ import annotations

from tests.plugins.catalog_and_install_support import _CRASH

__all__ = ["_CRASH"]
