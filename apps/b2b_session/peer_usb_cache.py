"""VUSB-04/05 virtual USB, the borrower's cache: resumable, verified, capped.

Layout, under ``<data_dir>/state/peer-usb-cache/<lender_id>/<lender_stable_id>/``:

- ``audio``            the verified file, served with Range by the borrower's routes
- ``audio.part``       a download in progress; resumed with ``Range: bytes=<size>-``
- ``audio.meta.json``  media type, byte size, sha256, whether a lender hash verified it
- ``track.json``       the lender's export row, so a cached track loads with the peer gone
- ``anlz-<points>.json`` the lender's own ``/anlz`` payload for that ``points``

Nothing here touches ``state.db``: borrowed tracks are never library tracks (VUSB-04).
The cap counts every byte under the cache root (audio, partials, analysis payloads, track
rows and each lender's saved export). Eviction removes whole track entries, least recently
used first (an entry's newest file mtime; serving audio touches it), until the total is
under ``VUSB_CACHE_MAX_BYTES``. It runs after every download attempt, completed or failed
(a failed one keeps its ``.part`` for resume), once more after the entry lock is released
(so concurrent downloads that skipped each other's locked entries still end under the cap),
and after every analysis, track-row or export write (``write_json_capped``). The entry
just written is never evicted; when the cap still cannot be met without it, that file is
removed again and the write refused (``VUSB_CACHE_FULL``). Downloads are admitted against
the cap too: each reserves the bytes it may still write (its per-file cap less its kept
``.part``), so concurrent transfers together never outgrow the cache, and one that does not
fit after eviction is refused (``VUSB_CACHE_FULL``) instead of filling the disk. A lender's saved export (at most 32 MB, one per lender) goes
only once that lender has no cached track left (oldest first): while it has some, it is
what lets them load with the peer gone.
"""

from __future__ import annotations

from .peer_usb_cache_download import (
    SUFFIX_FOR_MEDIA_TYPE,
    _admitted,
    _download_bytes,
    _reserved_remaining,
    cached_audio,
    ensure_audio,
    lease,
    mark_served,
    release,
    served_media_type,
    write_json_capped,
)
from .peer_usb_cache_evict import clear, evict, status
from .peer_usb_cache_ranges import (
    FetchControl,
    RangeWindow,
    RANGES_NAME,
    RANGES_SAVE_S,
    RANGE_TIMEOUT_S,
    _Range,
    _load_ranges,
    _save_ranges,
    download_ranges,
    ensure_ranged_audio,
    plan_ranges,
)
from .peer_usb_cache_state import (
    AUDIO_NAME,
    CACHE_RELPATH,
    DOWNLOAD_DEADLINE_S,
    DOWNLOAD_TIMEOUT_S,
    LOCK_WAIT_S,
    META_RESERVE_BYTES,
    VUSB_CACHE_MAX_BYTES,
    VUSB_FILE_MAX_BYTES,
    CachedAudio,
    _EVICT_LOCK,
    _LEASES,
    _LOCKS,
    _LOCKS_GUARD,
    _RESERVED,
    _RESERVE_GUARD,
    _entry_lock,
    _require_real_path_under,
    _size_or_zero,
    _under,
    cache_root,
    entry_dir,
    read_json,
    require_real_root,
    write_json,
)

__all__ = [
    "AUDIO_NAME",
    "CACHE_RELPATH",
    "DOWNLOAD_DEADLINE_S",
    "DOWNLOAD_TIMEOUT_S",
    "FetchControl",
    "LOCK_WAIT_S",
    "META_RESERVE_BYTES",
    "RANGES_NAME",
    "RANGES_SAVE_S",
    "RANGE_TIMEOUT_S",
    "RangeWindow",
    "SUFFIX_FOR_MEDIA_TYPE",
    "VUSB_CACHE_MAX_BYTES",
    "VUSB_FILE_MAX_BYTES",
    "CachedAudio",
    "cache_root",
    "clear",
    "download_ranges",
    "ensure_audio",
    "ensure_ranged_audio",
    "entry_dir",
    "evict",
    "lease",
    "mark_served",
    "plan_ranges",
    "read_json",
    "release",
    "require_real_root",
    "served_media_type",
    "status",
    "write_json",
    "write_json_capped",
]
