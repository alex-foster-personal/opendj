"""Tell a private checkout from a clone of the public Open DJ repository.

The public repository (github.com/alex-foster-personal/opendj) is a filtered
snapshot of the private one. Fixtures that hold real library data
(``tests/fixtures/rekordbox``, ``rb-usb-export`` and friends) are never
published, so in a public clone every test built on them can only ever
error. There, a missing fixture skips with :data:`PUBLIC_CLONE_REASON`.

In a private checkout nothing changes: a missing fixture still fails closed
unless ``MDT_ALLOW_MISSING_FIXTURES=1`` is set (ADR-0010).

The signal is the committed marker ``private-path-redacted``. The
publish recipe excludes it, so it exists in every private checkout and in no
public clone.
"""

from __future__ import annotations

from pathlib import Path

PRIVATE_CHECKOUT_MARKER: Path = Path(__file__).resolve().parents[1] / "fixtures" / ".private-checkout"

PUBLIC_CLONE_REASON = (
    "PUBLIC CLONE: this test needs a fixture that holds real library data and is not "
    "published in the public repository; it runs in the private repository only "
    "(tests/README.md, 'Fixtures')."
)


def is_public_clone(marker: Path = PRIVATE_CHECKOUT_MARKER) -> bool:
    """True when the private-checkout marker is absent (a public clone)."""
    return not marker.is_file()
