"""Swap a staged stem generation in the way production writers do, for tests.

``replace_bundle_dir`` takes the non-reentrant store writer lock itself for a bundle in the
shared store (``publish_bundle``, since #16735 on Tue 24 Nov 2026), and its docstring says
callers must not hold it. Tests that kept the older form, ``with bundle_lock(bundle):
replace_bundle_dir(...)``, flocked the same file twice from one process and waited on
themselves forever: the silent CI leg and nightly shard hangs in #17094. A bundle outside
the shared store has no store lock, so there the test still holds :func:`bundle_lock`
around the swap, as before.

-Claude
"""

from __future__ import annotations

from pathlib import Path

from apps.stems.bundle_lock import bundle_lock, is_shared_store_bundle, replace_bundle_dir


def swap_in(staged: Path, bundle: Path) -> None:
    """Replace ``bundle`` with ``staged`` under the lock its real writers use, taken once."""
    if is_shared_store_bundle(bundle):
        replace_bundle_dir(staged, bundle)
    else:
        with bundle_lock(bundle):
            replace_bundle_dir(staged, bundle)
