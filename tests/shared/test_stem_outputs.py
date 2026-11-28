"""LIBM-170: the stem-output classifier tells separation outputs from songs.

- [if] a path sits in a separation tool's output dir, or in a stem-named dir with the same stem suffix [then] it is a stem output, [else stop].
- [if] a released song merely titled Instrumental, Acapella or with a System/Stem-like word [then] it is not a stem output, [else stop].
"""

from __future__ import annotations

import pytest

from apps.shared.stem_outputs import is_stem_output, stem_output_signal

pytestmark = pytest.mark.requirement("LIBM-170")

PACK = "/Users/dev/Music/_incoming/clubsauna-acapella-techno-100"


@pytest.mark.parametrize(
    ("path", "signal"),
    [
        (f"{PACK}/vocals/033 - GAMPER & DADONI, Emily Roberts - Bittersweet Symphony - vocals.mp3", "stem-dir+suffix"),
        (f"{PACK}/stems/027_0UaMYEvWZi0ZqiDOoHU3YI-vocals.mp3", "separator-dir"),
        (f"{PACK}/stems/001 - Cardi B - WAP - instrumental.mp3", "separator-dir"),
        ("/Users/dev/Music/separated/htdemucs/Song/vocals.wav", "separator-dir"),
        ("/Users/dev/Music/out/htdemucs_ft/Song/drums.wav", "separator-dir"),
        ("/Users/dev/Music/out/bs_roformer/Song (Vocals).flac", "separator-dir"),
        ("/Users/dev/Music/mdt-stems/abc/bass.wav", "separator-dir"),
        ("/Users/dev/Music/pack/Drums/Song_drums.wav", "stem-dir+suffix"),
    ],
)
def test_separation_outputs_are_classified(path: str, signal: str) -> None:
    """[if] a path carries a separation-output signal [then] that exact signal is returned, [else stop]."""
    assert stem_output_signal(path) == signal


@pytest.mark.parametrize(
    "path",
    [
        "/Users/dev/Music/Manual Library/WFP OG/01 Bittersweet Symphony (feat. Emily Roberts).mp3",
        "/Users/dev/Music/Convert/Liked Songs/12 Beads on the Wind - Instrumental.mp3",
        "/Users/dev/Music/Dr. Dre/2001 Instrumental/04 Still D.R.E. - Instrumental.mp3",
        "/Users/dev/Music/Convert/Stop. And Listen/081 - LCD Soundsystem - Dance Yrself Clean.mp3",
        "/Users/dev/Music/Massano/In My System EP/04 The Feeling.mp3",
        "/Users/dev/Music/Acapellas/Artist - Song (Acapella).mp3",
        f"{PACK}/027_0UaMYEvWZi0ZqiDOoHU3YI.mp3",
        "/Users/dev/Music/Vocals.mp3",
        "/Users/dev/Music/vocals/Song I Love.mp3",
    ],
)
def test_released_songs_are_not_classified(path: str) -> None:
    """[if] a path is a full mix whose name only resembles a stem [then] it is not a stem output, [else stop]."""
    assert stem_output_signal(path) is None
    assert is_stem_output(path) is False
