"""B2BBOOTH-40..48: shared booth track transfer, engine side (``apps.b2b_session.booth_transfer``).

Real HTTP throughout: the lender is a ``ThreadingHTTPServer`` on loopback answering Range
requests exactly as the virtual USB export audio route does (206, Content-Range, audio/*);
the receiver is the product ``BoothTransfers`` driven by committed booth ops.

[if] a file is 32 MB or less [then] 16 streams, above it 32, [else stop].
[if] the received bytes do not hash to the load's sha256 [then] the deck never reads ready and nothing is cached, [else stop].
[if] streams break mid-range [then] each reopens from its last byte and the file still verifies, [else stop].
[if] a transfer is interrupted [then] the next attempt fetches only the missing bytes, [else stop].
[if] the booth ends, changes epoch or closes [then] every booth-received file is gone and files outside the booth cache stay, [else stop].
[if] this laptop owns the same sha256 [then] nothing is fetched, [else stop].
[if] queueing delay persists over the target [then] the window shrinks, below it the window grows, [else stop].

Sibling modules hold the tests; this file is the public import surface (issue #11003, parent #1390).

Split across ``test_booth_transfer_*.py`` with shared helpers in ``booth_transfer_support.py``.
The ``lender`` fixture is in ``tests/b2b_session/conftest.py`` (not loaded via ``pytest_plugins``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.b2b_session.booth_transfer_support import (  # noqa: F401
    EPOCH_A,
    EPOCH_B,
    LENDER_ID,
    SID,
    Lender,
    _RecordingWindow,
    _audio,
    _booth_files,
    _end,
    _handler,
    _load,
    _transfers,
    _wait,
)

pytestmark = [pytest.mark.requirement(f"B2BBOOTH-{n}") for n in range(40, 49)]

__all__ = [
    "EPOCH_A",
    "EPOCH_B",
    "LENDER_ID",
    "SID",
    "Lender",
    "_RecordingWindow",
    "_audio",
    "_booth_files",
    "_end",
    "_handler",
    "_load",
    "_transfers",
    "_wait",
]


def test_sibling_modules_hold_the_booth_transfer_contract_tests() -> None:
    """[if] CI still targets test_booth_transfer.py [then] the split siblings exist beside it, [else stop]."""
    root = Path(__file__).resolve().parent
    for name in (
        "booth_transfer_support.py",
        "test_booth_transfer_streams.py",
        "test_booth_transfer_receive.py",
        "test_booth_transfer_session.py",
        "test_booth_transfer_pacing.py",
        "test_booth_transfer_library_cache.py",
    ):
        assert (root / name).is_file(), name