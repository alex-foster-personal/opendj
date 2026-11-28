"""Playlist tree, uniqueness and COLLECTION integrity tests for rekordbox XML (DJIMPORT-06).

[if] a DJ_PLAYLISTS export is read [then] playlist trees and integrity rules hold, [else stop].
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apps.adapters.rekordbox_xml import read_rekordbox_xml

from tests.adapters.rekordbox_xml.reader_test_support import _one_track, _playlists

pytest_plugins = ["tests.adapters.rekordbox_xml.reader_test_support"]

pytestmark = pytest.mark.requirement("DJIMPORT-06")


@pytest.mark.parametrize(
    ("node", "named"),
    [
        ('<NODE Name="A" KeyType="0"/>', "Type=None is neither 0"),
        ('<NODE Name="A" Type="2" KeyType="0"/>', "Type='2' is neither 0"),
        ('<NODE Name="A" Type="1" KeyType=""/>', "KeyType='' is neither 0"),
        ('<NODE Name="A" Type="1" KeyType="2"/>', "KeyType='2' is neither 0"),
    ],
)
def test_an_unknown_node_or_key_type_stops_the_import(tmp_path: Path, node: str, named: str) -> None:
    """[if] a NODE Type is not 0/1 or a playlist KeyType is not 0/1 [then] reading raises naming the node, [else stop]."""
    with pytest.raises(ValueError, match=rf"NODE Name='A': {named}"):
        read_rekordbox_xml(_playlists(tmp_path, node))


def test_folder_and_both_key_types_still_read(tmp_path: Path) -> None:
    """[if] Type and KeyType carry their documented values [then] the tree reads, [else stop]."""
    path = tmp_path / "types.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="3" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK TrackID="4" Location="file://localhost/Volumes/Invented/b.mp3"/>'
        "</COLLECTION>"
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="3">'
        '<NODE Type="0" Name="F" Count="1"><NODE Type="1" Name="ById" KeyType="0" Entries="1"><TRACK Key="3"/></NODE></NODE>'
        '<NODE Type=" 1 " Name="ByPath" KeyType="1" Entries="0"/>'
        '<NODE Type="1" Name="NoKeyType" Entries="1"><TRACK Key="4"/></NODE>'
        "</NODE></PLAYLISTS></DJ_PLAYLISTS>"
    )
    lists = read_rekordbox_xml(path).library.playlists
    assert [(p.name, [c.name for c in p.children]) for p in lists] == [
        ("F", ["ById"]),
        ("ByPath", []),
        ("NoKeyType", []),
    ]
    assert lists[2].track_ids == ("rbxml_4",)
    assert lists[0].children[0].track_ids == ("rbxml_3",)


def test_a_track_with_no_track_id_stops_the_import(tmp_path: Path) -> None:
    """[if] a TRACK with a Location has no TrackID [then] reading raises naming its Location, [else stop]."""
    path = tmp_path / "no_id.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="1">'
        '<TRACK Name="Invented" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(
        ValueError, match=re.escape("Location='file://localhost/Volumes/Invented/a.mp3' has no TrackID")
    ):
        read_rekordbox_xml(path)


@pytest.mark.parametrize("entry", ["<TRACK/>", '<TRACK Key=" "/>'])
def test_a_playlist_entry_with_no_key_stops_the_import(tmp_path: Path, entry: str) -> None:
    """[if] a playlist TRACK has no Key or a blank one [then] reading raises naming the playlist, [else stop]."""
    with pytest.raises(ValueError, match=r"NODE Name='Gigs': a TRACK has no Key"):
        read_rekordbox_xml(_playlists(tmp_path, f'<NODE Type="1" Name="Gigs" KeyType="0" Entries="1">{entry}</NODE>'))


@pytest.mark.parametrize(
    ("root", "named"),
    [
        ('<NODE Name="ROOT">', "Type=None is not 0"),
        ('<NODE Type="1" Name="ROOT" KeyType="0">', "Type='1' is not 0"),
        ('<NODE Type="2" Name="ROOT">', "Type='2' is not 0"),
    ],
)
def test_a_root_node_that_is_not_a_folder_stops_the_import(tmp_path: Path, root: str, named: str) -> None:
    """[if] the top PLAYLISTS NODE is not Type 0 [then] reading raises naming the root, [else stop]."""
    path = tmp_path / "lists.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        f'<PLAYLISTS>{root}<NODE Type="1" Name="A" KeyType="0"/></NODE></PLAYLISTS></DJ_PLAYLISTS>'
    )
    with pytest.raises(ValueError, match=rf"PLAYLISTS: root NODE Name='ROOT': {named}"):
        read_rekordbox_xml(path)


def test_a_root_folder_written_with_spaces_still_reads(tmp_path: Path) -> None:
    """[if] the root NODE is Type " 0 " [then] its playlists read, [else stop]."""
    path = tmp_path / "lists.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        '<PLAYLISTS><NODE Type=" 0 " Name="ROOT" Count="1"><NODE Type="1" Name="A" KeyType="0" Entries="0"/></NODE></PLAYLISTS></DJ_PLAYLISTS>'
    )
    assert [p.name for p in read_rekordbox_xml(path).library.playlists] == ["A"]


@pytest.mark.parametrize(
    ("nodes", "named"),
    [
        (
            '<NODE Type="0" Name="F" Count="0"><NODE Type="1" Name="A" KeyType="0" Entries="0"/></NODE>',
            "folder NODE Name='F' Count='0' but 1 children are present",
        ),
        (
            '<NODE Type="0" Name="F"><NODE Type="1" Name="A" KeyType="0" Entries="0"/></NODE>',
            "folder NODE Name='F' has no Count",
        ),
    ],
)
def test_a_folder_that_declares_a_different_count_stops_the_import(tmp_path: Path, nodes: str, named: str) -> None:
    """[if] a folder's Count is missing or differs from its child nodes [then] reading raises naming the folder, [else stop]."""
    with pytest.raises(ValueError, match=re.escape(named)):
        read_rekordbox_xml(_playlists(tmp_path, nodes))


def test_a_root_that_declares_a_different_count_stops_the_import(tmp_path: Path) -> None:
    """[if] the top ROOT Count differs from its child nodes [then] reading raises naming the root, [else stop]."""
    path = tmp_path / "lists.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="2"><NODE Type="1" Name="A" KeyType="0" Entries="0"/></NODE></PLAYLISTS>'
        "</DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match=r"PLAYLISTS: root NODE Name='ROOT' Count='2' but 1 children are present"):
        read_rekordbox_xml(path)


def test_a_loop_on_a_pad_keeps_its_pad_as_a_hot_loop(tmp_path: Path) -> None:
    """[if] a Type 4 mark has Num 0-7 [then] it stays on that pad with the loop's length, and an unpadded loop stays a loop, [else stop]."""
    from apps.adapters.library_import import VendorIngestReport, store_cues

    cues = (
        read_rekordbox_xml(
            _one_track(
                tmp_path,
                "",
                '<POSITION_MARK Type="4" Start="10" End="12" Num="0"/>'
                '<POSITION_MARK Type="4" Start="20" End="24" Num="7"/>'
                '<POSITION_MARK Type="4" Start="30" End="31" Num="-1"/>',
            )
        )
        .library.tracks[0]
        .cues
    )
    assert [(c.type, c.index, c.position_ms, c.length_ms) for c in cues] == [
        ("hot", 0, 10000, 2000),
        ("hot", 7, 20000, 4000),
        ("loop", 2, 30000, 1000),
    ]
    stored = store_cues(cues, VendorIngestReport(vendor="rekordbox_xml", source="x"))
    assert [(c["kind"], c["slot"], c["in_ms"], c["out_ms"]) for c in stored] == [
        ("hot_cue", "A", 10000, 12000),
        ("hot_cue", "H", 20000, 24000),
        ("loop", None, 30000, 31000),
    ]


def test_a_comma_decimal_separator_reads_on_float_fields(tmp_path: Path) -> None:
    """[if] a float field uses a comma decimal separator, as the format allows [then] it reads as that value, [else stop]."""
    path = _one_track(
        tmp_path,
        'AverageBpm="128,5"',
        '<POSITION_MARK Type="0" Start="1,5" Num="0"/>',
    )
    track = read_rekordbox_xml(path).library.tracks[0]
    assert track.bpm == 128.5
    assert track.cues[0].position_ms == 1500


def test_a_collection_that_declares_more_tracks_than_it_holds_stops_the_import(tmp_path: Path) -> None:
    """[if] COLLECTION Entries is not the number of TRACK children [then] reading raises naming both, [else stop]."""
    path = tmp_path / "short.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="7" Name="Invented" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match=r"COLLECTION Entries='2' but 1 children are present"):
        read_rekordbox_xml(path)


@pytest.mark.parametrize(
    ("attrs", "named"),
    [
        ('Entries="2"', "Entries='2' but 1 children are present"),
        ('Entries="0"', "Entries='0' but 1 children are present"),
        ("", "has no Entries"),
    ],
)
def test_a_playlist_that_declares_a_different_count_stops_the_import(tmp_path: Path, attrs: str, named: str) -> None:
    """[if] a playlist's Entries is missing or is not its TRACK count [then] reading raises naming the playlist, [else stop]."""
    node = f'<NODE Type="1" Name="Gigs" KeyType="0" {attrs}><TRACK Key="3"/></NODE>'
    with pytest.raises(ValueError, match=rf"playlist NODE Name='Gigs' {named}"):
        read_rekordbox_xml(_playlists(tmp_path, node))


def test_two_marks_on_one_pad_stop_the_import_naming_the_track(tmp_path: Path) -> None:
    """[if] two POSITION_MARKs take the same hot-cue pad [then] reading raises naming the track and pad, [else stop]."""
    path = _one_track(
        tmp_path,
        "",
        '<POSITION_MARK Type="0" Start="1" Num="2"/><POSITION_MARK Type="0" Start="9" Num="2"/>',
    )
    with pytest.raises(ValueError, match=r"TrackID='7': two POSITION_MARKs take hot-cue pad 2"):
        read_rekordbox_xml(path)


def test_two_tracks_with_one_track_id_stop_the_import_naming_both_locations(tmp_path: Path) -> None:
    """[if] two non-skipped TRACKs share a TrackID [then] reading raises naming both locations, [else stop]."""
    path = tmp_path / "dup.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="5" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK TrackID="5" Location="file://localhost/Volumes/Invented/b.mp3"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(
        ValueError,
        match=r"TrackID='5' is on two tracks, 'file://localhost/Volumes/Invented/a.mp3' and 'file://localhost/Volumes/Invented/b.mp3'",
    ):
        read_rekordbox_xml(path)


@pytest.mark.parametrize("order", ["streaming_first", "local_first"])
def test_a_streaming_track_and_a_local_track_sharing_a_track_id_stop_the_import(tmp_path: Path, order: str) -> None:
    """[if] a skipped streaming TRACK and a local TRACK share a TrackID, in either order [then] reading raises naming both, [else stop]."""
    streaming = '<TRACK TrackID="5" Name="Streaming"/>'
    local = '<TRACK TrackID="5" Location="file://localhost/Volumes/Invented/a.mp3"/>'
    children = streaming + local if order == "streaming_first" else local + streaming
    path = tmp_path / "shared_skipped.xml"
    path.write_text(f'<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">{children}</COLLECTION></DJ_PLAYLISTS>')
    with pytest.raises(ValueError, match=r"TrackID='5' is on two tracks"):
        read_rekordbox_xml(path)


def test_two_collection_sections_stop_the_import(tmp_path: Path) -> None:
    """[if] DJ_PLAYLISTS holds two COLLECTION sections [then] reading raises instead of dropping the second, [else stop]."""
    path = tmp_path / "two_collections.xml"
    path.write_text('<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/><COLLECTION Entries="0"/></DJ_PLAYLISTS>')
    with pytest.raises(ValueError, match="has 2 <COLLECTION> sections, expected one"):
        read_rekordbox_xml(path)


def test_two_playlists_sections_stop_the_import(tmp_path: Path) -> None:
    """[if] DJ_PLAYLISTS holds two PLAYLISTS sections [then] reading raises instead of dropping the second's playlists, [else stop]."""
    path = tmp_path / "two_playlists.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="0"/></PLAYLISTS>'
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="0"/></PLAYLISTS>'
        "</DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match="has 2 <PLAYLISTS> sections, expected at most one"):
        read_rekordbox_xml(path)


def test_two_sibling_playlists_with_one_name_stop_the_import(tmp_path: Path) -> None:
    """[if] two playlists under one folder share a name [then] reading raises instead of replacing one's members, [else stop]."""
    path = tmp_path / "sibling_names.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/>'
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="2">'
        '<NODE Name="Warmup" Type="1" KeyType="0" Entries="0"/>'
        '<NODE Name="Warmup" Type="1" KeyType="0" Entries="0"/>'
        "</NODE></PLAYLISTS></DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match="appears twice under one folder"):
        read_rekordbox_xml(path)


def test_a_streaming_track_with_no_track_id_stops_the_import(tmp_path: Path) -> None:
    """[if] a streaming TRACK has no TrackID [then] reading raises before the location skip, [else stop]."""
    path = tmp_path / "stream_no_id.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="1">'
        '<TRACK Name="Streamed" Location="tidal:track:1"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match=re.escape("Location='tidal:track:1' has no TrackID")):
        read_rekordbox_xml(path)


@pytest.mark.parametrize(
    ("body", "named"),
    [
        ("", "holds 0 root NODEs"),
        ('<NODE Type="0" Name="A" Count="0"/><NODE Type="0" Name="B" Count="0"/>', "holds 2 root NODEs"),
    ],
)
def test_a_playlists_block_without_exactly_one_root_stops_the_import(tmp_path: Path, body: str, named: str) -> None:
    """[if] PLAYLISTS holds zero or several root NODEs [then] reading raises naming the count, [else stop]."""
    path = tmp_path / "roots.xml"
    path.write_text(
        f'<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="0"/><PLAYLISTS>{body}</PLAYLISTS></DJ_PLAYLISTS>'
    )
    with pytest.raises(ValueError, match=rf"PLAYLISTS {named}, expected exactly one"):
        read_rekordbox_xml(path)


def test_a_location_keyed_entry_that_matches_no_track_stops_the_import(tmp_path: Path) -> None:
    """[if] a KeyType=1 playlist entry names a Location no TRACK has [then] reading raises, [else stop]."""
    with pytest.raises(
        ValueError,
        match=r"NODE Name='By Path': Location='file://localhost/Volumes/Gone/x.mp3' matches no COLLECTION TRACK",
    ):
        read_rekordbox_xml(
            _playlists(
                tmp_path,
                '<NODE Type="1" Name="By Path" KeyType="1" Entries="1">'
                '<TRACK Key="file://localhost/Volumes/Gone/x.mp3"/></NODE>',
            )
        )


def test_a_track_id_entry_for_a_skipped_streaming_track_keeps_its_id_as_unresolved(tmp_path: Path) -> None:
    """[if] a TrackID-keyed entry names a streaming TRACK that was skipped [then] the id stays on the playlist
    for the ingest to count as unresolved, [else stop]."""
    path = tmp_path / "skipped_member.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="1" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK TrackID="2" Location="tidal:track:9"/>'
        "</COLLECTION>"
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="1">'
        '<NODE Type="1" Name="Mixed" KeyType="0" Entries="2">'
        '<TRACK Key="1"/><TRACK Key="2"/>'
        "</NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>"
    )
    result = read_rekordbox_xml(path)
    assert result.tracks_without_location == 1
    assert result.library.playlists[0].track_ids == ("rbxml_1", "rbxml_2")


def test_a_location_entry_for_a_skipped_streaming_track_keeps_its_id_as_unresolved(tmp_path: Path) -> None:
    """[if] a Location-keyed entry names a streaming TRACK that was skipped [then] the id stays on the playlist
    for the ingest to count as unresolved, [else stop]."""
    path = tmp_path / "skipped_location.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="1" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK TrackID="2" Location="tidal:track:9"/>'
        "</COLLECTION>"
        '<PLAYLISTS><NODE Type="0" Name="ROOT" Count="1">'
        '<NODE Type="1" Name="Mixed" KeyType="1" Entries="2">'
        '<TRACK Key="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK Key="tidal:track:9"/>'
        "</NODE></NODE></PLAYLISTS></DJ_PLAYLISTS>"
    )
    result = read_rekordbox_xml(path)
    assert result.library.playlists[0].track_ids == ("rbxml_1", "rbxml_2")


def test_a_track_id_entry_that_matches_no_track_stops_the_import(tmp_path: Path) -> None:
    """[if] a TrackID-keyed entry names no COLLECTION TRACK [then] reading raises naming the id, [else stop]."""
    with pytest.raises(ValueError, match=r"NODE Name='Gigs': TrackID='99' matches no COLLECTION TRACK"):
        read_rekordbox_xml(
            _playlists(tmp_path, '<NODE Type="1" Name="Gigs" KeyType="0" Entries="1"><TRACK Key="99"/></NODE>')
        )


def test_two_tracks_on_one_location_stop_the_import_naming_both_ids(tmp_path: Path) -> None:
    """[if] two non-skipped TRACKs share a Location [then] reading raises naming both TrackIDs, [else stop]."""
    path = tmp_path / "dup_location.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="5" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        '<TRACK TrackID="6" Location="file://localhost/Volumes/Invented/a.mp3"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(
        ValueError,
        match=r"Location='file://localhost/Volumes/Invented/a.mp3' is on two tracks, TrackID='5' and TrackID='6'",
    ):
        read_rekordbox_xml(path)


def test_two_skipped_streaming_tracks_on_one_location_stop_the_import(tmp_path: Path) -> None:
    """[if] two skipped streaming TRACKs share a Location [then] reading raises naming both TrackIDs, [else stop]."""
    path = tmp_path / "dup_streaming.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="8" Location="tidal:track:9"/>'
        '<TRACK TrackID="9" Location="tidal:track:9"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    with pytest.raises(ValueError, match=r"Location='tidal:track:9' is on two tracks, TrackID='8' and TrackID='9'"):
        read_rekordbox_xml(path)


def test_several_tracks_with_no_location_are_all_skipped_not_refused(tmp_path: Path) -> None:
    """[if] several TRACKs have no Location [then] each is skipped and counted, none is refused as a duplicate, [else stop]."""
    path = tmp_path / "blank.xml"
    path.write_text(
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION Entries="2">'
        '<TRACK TrackID="8"/>'
        '<TRACK TrackID="9"/>'
        "</COLLECTION></DJ_PLAYLISTS>"
    )
    assert read_rekordbox_xml(path).tracks_without_location == 2
