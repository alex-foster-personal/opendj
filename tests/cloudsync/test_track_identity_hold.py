"""CLOUDSYNC-07 hold-back and cross-batch identity remap.

Unidentifiable inferred-tier tracks stay local so they cannot mint a
path-tier PK the hub cannot collapse. Identity-bearing rows still sync.
A collapse remap has to outlive one ``hub_apply`` batch: first-sync splits
tracks and playlists across HTTP requests (``PUSH_BATCH_ROWS`` is 200).

[if] an unidentifiable track has a multi-batch remap [then] it holds local, lands, [else stop].

Sibling modules hold the tests; this file is the public import surface.
Split across ``test_track_identity_hold_{support,sync,remap_locks}.py``
(issue #11038, parent #1390).
"""

from __future__ import annotations

from tests.cloudsync.test_track_identity_hold_support import (  # noqa: F401
    _LOSER,
    _PLAYLIST,
    _SURVIVOR,
    _incoming_playlist,
    _membership_ids,
)

__all__ = [
    "_LOSER",
    "_PLAYLIST",
    "_SURVIVOR",
    "_incoming_playlist",
    "_membership_ids",
]
