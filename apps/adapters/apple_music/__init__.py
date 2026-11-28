"""Apple Music Library.xml reader (DJIMPORT-15955).

Turns an exported ``Library.xml`` into an ``OpenDjLibrary``. Wiring it into
``library_import`` as a vendor is a later step; this package only reads.
"""

from __future__ import annotations

from apps.adapters.apple_music.reader import (
    AppleMusicLibrary,
    AppleMusicLibraryError,
    read_apple_music_library,
)

__all__ = [
    "AppleMusicLibrary",
    "AppleMusicLibraryError",
    "read_apple_music_library",
]
