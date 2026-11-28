"""USB verify engine + CLI.

Hash every file on the drive. Classify each as:

* ``OK``        -- expected + bytes match.
* ``MISSING``   -- expected but not present on drive.
* ``EXTRA``     -- on drive but not expected (and no RENAMED match).
* ``CORRUPTED`` -- on drive, hash differs from canonical.
* ``RENAMED``   -- on drive at an unexpected path, but its hash matches
  some canonical track's ``content_hash``.

Also sanity-checks every ``.m3u8`` under ``<drive>/Playlists/``: every
relative line must resolve to a file classified OK.

CLI usage::

    python -m apps.sync.usb.verify --profile usb-profiles/example.yaml
    python -m apps.sync.usb.verify --profile ... --json private-path-redacted
    python -m apps.sync.usb.verify --profile ... --only-drift
    python -m apps.sync.usb.verify --profile ... --skip-playlists
    python -m apps.sync.usb.verify --pioneer-export /Volumes/STICK
    python -m apps.sync.usb.verify --pioneer-export /Volumes/STICK --expected expected.json

Exit codes
----------

Hash mode:

* 0 -- everything OK.
* 2 -- profile load error.
* 3 -- preflight failure.
* 5 -- drift reported.

Pioneer export mode (``--pioneer-export``):

* 0 -- rekordbox export; no ``--expected`` or every expected field matches.
* 2 -- path missing / not a Pioneer tree.
* 4 -- not a rekordbox export (overlay-only OneLibrary).
* 5 -- expected given and at least one ABSENT or MISMATCH.
"""

from __future__ import annotations

import sys

from apps.sync.usb.state import load_canonical_tracks  # noqa: F401  # monkeypatch target
from apps.sync.usb.verify_cli import main
from apps.sync.usb.verify_eject import (  # noqa: F401
    EjectReceipt,
    EjectRefused,
    eject_after_verify,
    require_successful_verification,
)
from apps.sync.usb.verify_engine import (  # noqa: F401
    _hash_parallel,
    plan_from_verify,
    report_to_jsonable,
    verify_drive,
)
from apps.sync.usb.verify_parallel import (  # noqa: F401
    JoinedReceipt,
    StickReceipt,
    verify_parallel_copy,
)
from apps.sync.usb.verify_types import (  # noqa: F401
    FileReport,
    FileStatus,
    VerifyReport,
    VolumeUuidLookup,
)

__all__ = [
    "EjectReceipt",
    "EjectRefused",
    "FileReport",
    "FileStatus",
    "JoinedReceipt",
    "StickReceipt",
    "VerifyReport",
    "VolumeUuidLookup",
    "eject_after_verify",
    "load_canonical_tracks",
    "main",
    "plan_from_verify",
    "report_to_jsonable",
    "require_successful_verification",
    "verify_drive",
    "verify_parallel_copy",
]

if __name__ == "__main__":
    sys.exit(main())
