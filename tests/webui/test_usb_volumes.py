"""USB volume tracker: pure classify + stub HTTP (#328).

Simulation hardening (ported from PR #412, adapted to the env gate): the
simulated-volume POST mounts only when MDT_USB_SIMULATION=1, simulated rows
never leak into an ungated app, and discovery fails explicitly (503) instead
of fail-soft empty lists.

Sibling modules hold the tests; this file is the public import surface.

Split across ``test_usb_volumes_{classify,simulation,http,scan,health}.py`` and
``usb_volumes_test_support.py`` (issue #11018, parent #1390).
"""

from __future__ import annotations

pytest_plugins = ["tests.webui.usb_volumes_test_support"]

from tests.webui.usb_volumes_test_support import (  # noqa: F401
    _DISABLED_BY_STORE_PROFILE_GATE,
    _DISABLED_LOCALLY_GATE,
    _ENABLED_GATE,
    _empty_root,
    _listed_stick,
    _make_app,
    _reset_usb_state,
    _scan_in_thread,
    client,
)

__all__ = [
    "_DISABLED_BY_STORE_PROFILE_GATE",
    "_DISABLED_LOCALLY_GATE",
    "_ENABLED_GATE",
    "_empty_root",
    "_listed_stick",
    "_make_app",
    "_reset_usb_state",
    "_scan_in_thread",
    "client",
]
