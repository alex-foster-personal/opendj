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


# What else a public clone lacks, beside real-library fixtures. Each reason names the gap so a
# skipped line in a public run says why; a private checkout runs (and fails closed on) all of it.
FROZEN_REQUIREMENTS_REASON = (
    "PUBLIC CLONE: .planning/REQUIREMENTS.md is published frozen at an earlier version, so "
    "requirement IDs added since then are not in this clone's reqs.json."
)
MODAL_REASON = (
    "PUBLIC CLONE: needs the `modal` package (the private cloud stem farm); run "
    "`uv run --with modal pytest` to include these tests."
)


def require_published(path: Path | str, what: str) -> None:
    """Skip in a public clone when ``path`` (a file the snapshot withholds) is absent.

    A private checkout is never skipped here: there a missing file is a real failure.
    ``path`` may be repo-relative; a redacted literal (``private-path-redacted``) is absent too.
    """
    import pytest

    target = Path(path)
    if not target.is_absolute():
        target = Path(__file__).resolve().parents[2] / target
    if is_public_clone() and not target.exists():
        pytest.skip(f"PUBLIC CLONE: {what} is not published in the public repository.")


def skip_in_public_clone(reason: str) -> None:
    """Skip with ``reason`` (which must start with ``PUBLIC CLONE:``) in a public clone only."""
    import pytest

    if not reason.startswith("PUBLIC CLONE:"):
        raise ValueError(f"a public-clone skip reason must start with 'PUBLIC CLONE:': {reason!r}")
    if is_public_clone():
        pytest.skip(reason)


REWRITTEN_PROFANITY_REASON = (
    "PUBLIC CLONE: the snapshot rewrites profanity in published text, so the request denylist and "
    "the words this test checks against it no longer match."
)

PRIVATE_HISTORY_REASON = (
    "PUBLIC CLONE: replays a commit from the private development history, which a public clone does not have."
)

FROZEN_LOCATE_REASON = (
    "PUBLIC CLONE: apps/reconcile/locate.py is published at an earlier reviewed version (the current "
    "one carries deployment-specific path rewrites), so it predates the Candidate move to contract.py."
)
