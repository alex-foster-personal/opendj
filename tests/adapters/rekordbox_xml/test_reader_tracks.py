"""Track, cue, tempo and COLLECTION shape tests for rekordbox XML (DJIMPORT-06).

[if] a DJ_PLAYLISTS export is read [then] track fields, cues and grid stay intact, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.adapters.rekordbox_xml import read_rekordbox_xml
from apps.adapters.rekordbox_xml.reader import location_to_path

from tests.adapters.rekordbox_xml.reader_test_support import (
    MINIMAL_TRACK_XML,
    _one_track,
)

pytest_plugins = ["tests.adapters.rekordbox_xml.reader_test_support"]

pytestmark = pytest.mark.requirement("DJIMPORT-06")


def test_tracks_fields_and_product(parsed) -> None:
    """[if] a TRACK carries tags, rating and color [then] they map to open-dj fields, [else stop]."""
    assert parsed.product == "Lexicon"
    assert parsed.tracks_without_location == 1  # the streaming entry
    one = parsed.library.tracks[0]
    assert one.file_path == "/Volumes/Invented DJ/Invented Tune.mp3"
    assert (one.title, one.artists, one.album) == ("Invented Tune", ("Invented Artist",), "Invented LP")
    assert (one.bpm, one.key_camelot, one.rating, one.play_count) == (128.0, "Am", 4, 7)
    assert one.duration_ms == 242000
    assert one.color_rgb == 0xFF007F
    assert one.extensions["x_comment"] == "peak time"
    assert [(b.position_ms, b.bpm) for b in one.beats] == [(25, 128.0)]


def test_position_marks_keep_pads_memory_and_loops(parsed) -> None:
    """[if] a mark has Num 2, Num -1 or Type 4 [then] it is pad 2, a memory cue or a loop, [else stop]."""
    cues = parsed.library.tracks[0].cues
    assert [(c.type, c.index, c.position_ms, c.length_ms) for c in cues] == [
        ("hot", 2, 32000, None),
        ("memory", 1, 1000, None),
        ("loop", 2, 64000, 4000),
    ]
    assert cues[0].color_rgb == (40 << 16) | (226 << 8) | 20


def test_playlists_resolve_by_track_id_and_by_location(parsed) -> None:
    """[if] playlists key tracks by TrackID or Location, inside folders [then] both resolve, [else stop]."""
    gigs, by_path = parsed.library.playlists
    assert gigs.name == "Gigs" and gigs.track_ids == ()
    assert gigs.children[0].name == "Invented Friday"
    assert gigs.children[0].track_ids == ("rbxml_12", "rbxml_11")
    assert by_path.track_ids == ("rbxml_11",)


def test_locations_decode_for_macos_and_windows() -> None:
    """[if] a Location is a file URL [then] it decodes to a local path, and anything else is None, [else stop]."""
    assert (
        location_to_path("file://localhost/Volumes/Invented%20DJ/a%20b/c%C3%A9.mp3")
        == "/Volumes/Invented DJ/a b/c\u00e9.mp3"
    )
    assert location_to_path("file://localhost/C:/Music/x.mp3") == "C:/Music/x.mp3"
    assert location_to_path("file:///Volumes/Invented/a.mp3") == "/Volumes/Invented/a.mp3"
    assert location_to_path("file://LOCALHOST/Volumes/Invented/a.mp3") == "/Volumes/Invented/a.mp3"
    # A share on another host keeps its host as a UNC path, never a local one.
    assert location_to_path("file://nas/share/a%20b.mp3") == "//nas/share/a b.mp3"
    assert location_to_path("tidal:tracks:1") is None
    assert location_to_path("") is None


def test_a_file_that_is_not_dj_playlists_is_refused(tmp_path: Path) -> None:
    """[if] the XML root is not DJ_PLAYLISTS [then] reading raises, [else stop]."""
    path = tmp_path / "other.xml"
    path.write_text("<NML/>")
    with pytest.raises(ValueError, match="not a rekordbox XML library"):
        read_rekordbox_xml(path)


@pytest.mark.parametrize(
    ("attr", "field", "expected"), [('PlayCount="7,0"', "play_count", 7), ('Rating="153,0"', "rating", 3)]
)
def test_a_comma_decimal_whole_number_is_read_as_that_whole_number(
    tmp_path: Path, attr: str, field: str, expected: int
) -> None:
    """[if] a whole-number field is written with a comma decimal, such as 7,0 [then] it reads as that whole number, not an abort, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, attr)).library.tracks
    assert getattr(track, field) == expected


@pytest.mark.parametrize(
    ("attrs", "marks", "named"),
    [
        ('AverageBpm="fast"', "", "AverageBpm='fast'"),
        ('Colour="0xZZ"', "", "Colour='0xZZ'"),
        ("", '<POSITION_MARK Type="0" Start="1,5,6" Num="0"/>', "Start='1,5,6'"),
        ('Rating="153.9"', "", "Rating='153.9' is not a whole number"),
        ('PlayCount="-3"', "", "PlayCount='-3' is negative"),
        ('PlayCount="1e30"', "", "PlayCount='1e30' is too large to store"),
        ('PlayCount="1e1000000"', "", "PlayCount='1e1000000' is too large to store"),
        ('PlayCount="9223372036854775808"', "", "PlayCount='9223372036854775808' is too large to store"),
        ('PlayCount="7.0000000000000001"', "", "PlayCount='7.0000000000000001' is not a whole number"),
        ('TotalTime="1e100"', "", "TotalTime='1e100' is too large to store"),
        ('TotalTime="1e308"', "", "TotalTime='1e308' is too large to store"),
        ("", '<POSITION_MARK Type="0" Start="1" Num="2.9"/>', "Num='2.9' is not a whole number"),
        (
            "",
            '<POSITION_MARK Type="0" Start="1" Num="1" Red="40.5" Green="0" Blue="0"/>',
            "Red='40.5' is not a whole number",
        ),
        ("", '<POSITION_MARK Type="0" Start="1" Num="1" Red="40"/>', "Red, Green and Blue must be given together"),
        ("", '<POSITION_MARK Type="0" Start="1" Num="1" Green="x"/>', "Green='x' is not a number"),
        ("", '<POSITION_MARK Type="0" Start="1" Num="1" Red="256" Green="0" Blue="0"/>', "Red='256' is outside 0-255"),
        ("", '<POSITION_MARK Type="0" Start="1" Num="8"/>', "Num='8' is neither -1"),
        ("", '<POSITION_MARK Type="0" Start="1" Num="-2"/>', "Num='-2' is neither -1"),
        ('Rating="999"', "", "Rating='999' is not a rekordbox rating"),
        ('Rating="100"', "", "Rating='100' is not a rekordbox rating"),
        ('Colour="-1"', "", "Colour='-1' is not a 24-bit RGB color"),
        ('Colour="0x1FF007F"', "", "Colour='0x1FF007F' is not a 24-bit RGB color"),
        ('TotalTime="-5"', "", "TotalTime='-5' is negative"),
        ("", '<POSITION_MARK Type="0" Start="-1" Num="0"/>', "Start='-1' is negative"),
        ("", '<POSITION_MARK Start="1" Num="0"/>', "POSITION_MARK Type=None is not a rekordbox mark type"),
        ("", '<POSITION_MARK Type="9" Start="1" Num="0"/>', "POSITION_MARK Type='9' is not a rekordbox mark type"),
        ("", '<POSITION_MARK Type="0" Num="0"/>', "POSITION_MARK has no Start"),
        ("", '<POSITION_MARK Type="0" Start="" Num="0"/>', "POSITION_MARK has no Start"),
        ("", '<POSITION_MARK Type="4" Start="64" Num="-1"/>', "loop End=None is not after Start='64'"),
        ("", '<POSITION_MARK Type="4" Start="64" End="64" Num="-1"/>', "loop End='64' is not after Start='64'"),
        ("", '<POSITION_MARK Type="4" Start="64" End="60" Num="-1"/>', "loop End='60' is not after Start='64'"),
        ("", '<POSITION_MARK Type="4" Start="64" End="-1" Num="-1"/>', "End='-1' is negative"),
        ("", '<TEMPO Inizio="0.025"/>', "TEMPO needs both Inizio and Bpm"),
        ("", '<TEMPO Bpm="128"/>', "TEMPO needs both Inizio and Bpm"),
        ("", '<TEMPO Inizio="-0.5" Bpm="128"/>', "Inizio='-0.5' is negative"),
        ("", '<TEMPO Inizio="0" Bpm="0"/>', "TEMPO Bpm='0' is not positive"),
    ],
)
def test_a_malformed_number_stops_the_import_naming_track_and_attribute(
    tmp_path: Path, attrs: str, marks: str, named: str
) -> None:
    """[if] a numeric attribute does not parse [then] reading fails naming the track and attribute, [else stop]."""
    with pytest.raises(ValueError, match=rf"TrackID='7': {named}"):
        read_rekordbox_xml(_one_track(tmp_path, attrs, marks))


def test_blank_numbers_are_missing_not_errors(tmp_path: Path) -> None:
    """[if] numeric attributes are blank [then] they read as missing and the import goes on, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, 'AverageBpm="" Rating="" Colour="" PlayCount=""')).library.tracks
    assert (track.bpm, track.rating, track.color_rgb, track.play_count) == (None, None, None, 0)


@pytest.mark.requirement("DJIMPORT-10053")
def test_every_descriptive_attribute_reads_into_a_typed_extension() -> None:
    """[if] a TRACK carries every descriptive attribute [then] each lands typed on extensions, [else stop]."""
    (track,) = read_rekordbox_xml(MINIMAL_TRACK_XML).library.tracks
    assert track.extensions == {
        "x_genre": "Invented House",
        "x_label": "Invented Records",
        "x_remixer": "Invented Remixer",
        "x_composer": "Invented Composer",
        "x_grouping": "Invented Group",
        "x_year": 2019,
        "x_date_added": "2026-11-08",
        "x_mix": "Invented Extended Mix",
        "x_bitrate": 320,
        "x_sample_rate": 44100,
        "x_size": 9812345,
    }
    for key in ("x_year", "x_bitrate", "x_sample_rate", "x_size"):
        assert type(track.extensions[key]) is int


@pytest.mark.requirement("DJIMPORT-10053")
def test_text_attributes_are_stripped_and_blank_or_absent_ones_add_no_key(tmp_path: Path) -> None:
    """[if] a text attribute is blank or absent [then] no extension key is added, [else stop]."""
    (track,) = read_rekordbox_xml(
        _one_track(tmp_path, 'Genre="  Techno  " Label="" Year="0" BitRate=""')
    ).library.tracks
    assert track.extensions == {"x_genre": "Techno"}


@pytest.mark.parametrize(
    ("attrs", "named"),
    [
        ('Year="nineteen"', "Year='nineteen' is not a number"),
        ('BitRate="320.5"', "BitRate='320.5' is not a whole number"),
        ('SampleRate="-44100"', "SampleRate='-44100' is negative"),
        ('Size="1e30"', "Size='1e30' is too large to store"),
        ('DateAdded="08/11/2026"', "DateAdded='08/11/2026' is not a YYYY-MM-DD date"),
        ('DateAdded="2026-02-30"', "DateAdded='2026-02-30' is not a YYYY-MM-DD date"),
        ('DateAdded="20261108"', "DateAdded='20261108' is not a YYYY-MM-DD date"),
    ],
)
@pytest.mark.requirement("DJIMPORT-10053")
def test_a_malformed_extension_attribute_stops_the_read_naming_track_and_attribute(
    tmp_path: Path, attrs: str, named: str
) -> None:
    """[if] Year, BitRate, SampleRate, Size or DateAdded is malformed [then] reading fails naming it, [else stop]."""
    with pytest.raises(ValueError, match=rf"TrackID='7': {named}"):
        read_rekordbox_xml(_one_track(tmp_path, attrs))


@pytest.mark.parametrize(
    ("seconds", "ms"),
    [
        (
            "9223372036854775",
            9223372036854775000,
        ),  # 2**63 - 1 ms bound: converting to float first rounded this past the limit
        ("1.2345", 1234),
        ("1.2355", 1236),  # ties round to even, as the float path did
        ("0,5", 500),
    ],
)
def test_a_time_near_the_store_limit_is_scaled_exactly(tmp_path: Path, seconds: str, ms: int) -> None:
    """[if] TotalTime is a large but storable number of seconds [then] it scales to milliseconds exactly, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, f'TotalTime="{seconds}"')).library.tracks
    assert track.duration_ms == ms


def test_a_zero_with_a_large_exponent_reads_as_zero(tmp_path: Path) -> None:
    """[if] a whole number is zero with a large exponent [then] it reads as 0, not as too large, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, 'PlayCount="0e1000000"')).library.tracks
    assert track.play_count == 0


def test_whole_numbers_written_as_decimals_still_read(tmp_path: Path) -> None:
    """[if] a whole number is written as 2.0 [then] it reads as 2, so the integral check does not overshoot, [else stop]."""
    (track,) = read_rekordbox_xml(
        _one_track(tmp_path, 'Rating="153.0" PlayCount="7.0"', '<POSITION_MARK Type="0" Start="1" Num="2.0"/>')
    ).library.tracks
    assert (track.rating, track.play_count) == (3, 7)
    assert [(c.type, c.index) for c in track.cues] == [("hot", 2)]


@pytest.mark.parametrize("count", [2**53 + 1, 2**63 - 1])
def test_a_whole_number_past_float_precision_keeps_every_digit(tmp_path: Path, count: int) -> None:
    """[if] a whole number is past 2**53 but within what the store holds [then] it reads exactly, never rounded or rejected, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, f'PlayCount="{count}"')).library.tracks
    assert track.play_count == count


def test_a_hot_cue_with_no_pad_number_is_a_memory_cue(tmp_path: Path) -> None:
    """[if] a Type 0 mark has no Num [then] it is a memory cue at its ordinal, never a pad, [else stop]."""
    (track,) = read_rekordbox_xml(
        _one_track(
            tmp_path,
            "",
            '<POSITION_MARK Type="0" Start="1" Num="0"/>'
            '<POSITION_MARK Type="0" Start="2"/>'
            '<POSITION_MARK Type="0" Start="3" Num=""/>',
        )
    ).library.tracks
    assert [(c.type, c.index, c.position_ms) for c in track.cues] == [
        ("hot", 0, 1000),
        ("memory", 1, 2000),
        ("memory", 2, 3000),
    ]


def test_an_export_with_no_collection_is_refused(tmp_path: Path) -> None:
    """[if] DJ_PLAYLISTS has no COLLECTION [then] reading raises instead of importing nothing, [else stop]."""
    path = tmp_path / "truncated.xml"
    path.write_text('<DJ_PLAYLISTS Version="1.0.0"><PRODUCT Name="rekordbox"/></DJ_PLAYLISTS>')
    with pytest.raises(ValueError, match="has no <COLLECTION>"):
        read_rekordbox_xml(path)


def test_an_empty_collection_is_an_empty_library(tmp_path: Path) -> None:
    """[if] COLLECTION is present but empty [then] the library is empty and no error is raised, [else stop]."""
    path = tmp_path / "empty.xml"
    path.write_text('<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/></DJ_PLAYLISTS>')
    assert read_rekordbox_xml(path).library.tracks == ()


def test_every_valid_rating_pad_and_color_edge_still_reads(tmp_path: Path) -> None:
    """[if] values sit on the edges of their ranges [then] they read, so the new checks do not overshoot, [else stop]."""
    (track,) = read_rekordbox_xml(
        _one_track(
            tmp_path,
            'Rating="255" Colour="0xFFFFFF"',
            '<POSITION_MARK Type="0" Start="1" Num="7" Red="255" Green="0" Blue="255"/>'
            '<POSITION_MARK Type="0" Start="2" Num="-1" Red="0" Green="0" Blue="0"/>',
        )
    ).library.tracks
    assert (track.rating, track.color_rgb) == (5, 0xFFFFFF)
    assert [(c.type, c.index, c.color_rgb) for c in track.cues] == [("hot", 7, 0xFF00FF), ("memory", 1, 0)]
    for raw, stars in (("0", 0), ("51", 1), ("204", 4)):
        (one,) = read_rekordbox_xml(_one_track(tmp_path, f'Rating="{raw}"')).library.tracks
        assert one.rating == stars


def test_valid_marks_and_grid_at_their_edges_still_read(tmp_path: Path) -> None:
    """[if] marks sit on valid edges [then] they read, so the new checks do not overshoot, [else stop]."""
    (track,) = read_rekordbox_xml(
        _one_track(
            tmp_path,
            'TotalTime="0"',
            '<TEMPO Inizio="0" Bpm="0.5"/>'
            '<POSITION_MARK Type="0" Start="0" Num="0"/>'
            '<POSITION_MARK Type=" 3 " Start="1"/>'
            '<POSITION_MARK Type="0" Start="2" End="1" Num="1"/>'
            '<POSITION_MARK Type="4" Start="3" End="3.001" Num="-1"/>',
        )
    ).library.tracks
    assert track.duration_ms == 0
    assert [(b.position_ms, b.bpm) for b in track.beats] == [(0, 0.5)]
    assert [(c.type, c.position_ms, c.length_ms) for c in track.cues] == [
        ("hot", 0, None),
        ("load", 1000, None),
        ("hot", 2000, None),
        ("loop", 3000, 1),
    ]


def test_zero_bpm_is_unanalyzed_and_a_negative_bpm_stops_the_import(tmp_path: Path) -> None:
    """[if] AverageBpm is 0.00 [then] it reads as missing (rekordbox's unanalyzed value), and a negative one raises, [else stop]."""
    (track,) = read_rekordbox_xml(_one_track(tmp_path, 'AverageBpm="0.00"')).library.tracks
    assert track.bpm is None
    (track,) = read_rekordbox_xml(_one_track(tmp_path, 'AverageBpm="0.5"')).library.tracks
    assert track.bpm == 0.5
    with pytest.raises(ValueError, match=r"TrackID='7': AverageBpm='-1' is negative"):
        read_rekordbox_xml(_one_track(tmp_path, 'AverageBpm="-1"'))
