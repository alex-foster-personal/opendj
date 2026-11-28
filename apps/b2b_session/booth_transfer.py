"""B2BBOOTH-40..49 shared booth track transfer, engine side.

Contract: private-path-redacted v3 "Resolving a load". Every laptop renders every
deck, so on a committed ``load`` EACH laptop's engine resolves the track:

- the loading DJ's own laptop: its own library id (``owner_track_id``), and it LENDS that id to
  the partner for this epoch (``lends``; the export routes honor it beside lent playlists);
- the other laptop: its own library first, by audio sha256 (``find_owned``; a hit is never
  transferred), else the file from the loading DJ's laptop over the virtual USB audio route
  through the paired door, as ``streams_for(size)`` parallel Range streams (16, or 32 above
  32 MB: private-path-redacted), whole-file sha256 verified BEFORE it is ready, into
  the BOOTH cache (``<data_dir>/state/booth-cache``, separate from the borrowed-USB cache).
  The resolved id is the virtual USB borrower id ``usb-peer-<lender_id>-<owner_track_id>``,
  so the deck-load path (``/api/v1/b2b/usb/tracks/{id}``) works unchanged.

The booth cache is deleted whole on ``end``, an epoch change, a booth close or an unpair
(``close``): booth-received files never outlive the set (B2BBOOTH-46).

Pacing (B2BBOOTH-44): a transfer fills the link queue and inflates the round trip that control
traffic pays (S3R: 10 -> 35-61 ms at 5 ms one-way). ``Pacer`` is a receiver-driven scavenger:
LEDBAT's delay target (RFC 6817) applied the rLEDBAT way (RFC 9840: the RECEIVER bounds what the
sender may send), at application level. Range streams request window-sized sub-ranges only
while bytes requested-but-not-received stay under one shared window, so the queue the sender
can build is bounded by it. A door round-trip probe measures the queueing delay over the lowest
round trip seen (per-minute minima, 10 minutes) through LEDBAT's noise filter (the minimum of
the last two samples); the window shrinks when that delay exceeds ``CFG.TARGET_QDELAY_MS`` and
grows while it is below and the streams actually fill it (window validation, RFC 7661). Throttling READS was measured first and does
not bound the queue: the kernel fills each socket's receive buffer regardless
(private-path-redacted, rounds 1-3).

Hook into the engine booth (S1b; it cannot import this package: import-linter keeps the B2B
siblings independent, so the web UI layer wires it, ``b2b_booth_transfer_hook``): the booth's
commit watcher wakes a thread that runs ``BoothTransfers.sync_from(booth)`` (committed ops into
``observe``), and ``BoothTransfers.close(reason)`` runs when the booth closes or the pairing is
forgotten. ``deck_resolution(deck)`` is what the booth state shows per deck.
"""

from .booth_transfer_config import (  # noqa: F401  # re-exported: public surface is apps.b2b_session.booth_transfer
    CFG,
    booth_entry,
    booth_root,
    streams_for,
)
from .booth_transfer_jobs import BoothLog, Job, JobState  # noqa: F401
from .booth_transfer_library import library_owners  # noqa: F401
from .booth_transfer_pacing import Pacer, RttProbe  # noqa: F401
from .booth_transfer_transfers import BoothTransfers  # noqa: F401
