"""Pure USB import planning over synthetic production models, without mounted files."""

from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Literal

import pytest

from apps.sync.usb.stick_import_plan import StickImportPlan, plan_stick_import
from apps.sync.usb.stick_model import StickHistory, StickLibrary, StickPlaylist, StickTrack


@pytest.fixture
def library() -> StickLibrary:
    tracks = tuple(
        StickTrack(
            id=f"track-{n}",
            pdb_id=n,
            title=f"Title {n}",
            artist=f"Artist {n}",
            album=f"Album {n}",
            genre=None,
            key=None,
            bpm=None,
            duration_s=None,
            rating=0,
            play_count=0,
            file_path=f"/Contents/Track {n}.MP3",
            analyze_path=None,
            artwork_id=0,
            artwork_path=None,
            date_added=None,
        )
        for n in range(1, 6)
    )
    playlists = (
        StickPlaylist("pl-1", 1, "First", None, False, 0, ("track-3", "track-1", "track-4")),
        StickPlaylist("pl-2", 2, "Second", None, False, 1, ("track-4", "track-2", "track-3")),
        StickPlaylist("pl-3", 3, "Folder", None, True, 2, ()),
    )
    return StickLibrary(
        volume_uuid="synthetic",
        tracks=tracks,
        tracks_by_pdb_id={t.pdb_id: t for t in tracks},
        playlists=playlists,
        history=(StickHistory("hist-1", 1, "History", ("track-5",)),),
        playlist_entry_count=6,
        pdb_size=0,
        pdb_mtime_ns=0,
        parse_ms=0,
    )


def _absent(source: Path, destination: Path) -> bool:
    return False


def _no_presence_check(source: Path, destination: Path) -> bool:
    raise AssertionError("presence must not be checked")


def _plan(
    library: StickLibrary,
    tmp_path: Path,
    *,
    scope: Literal["stick", "playlists", "tracks"] = "stick",
    ids: Sequence[str] = (),
    file_mode: Literal["copy", "reference"] = "copy",
    present: Callable[[Path, Path], bool] = _absent,
) -> StickImportPlan:
    return plan_stick_import(
        library,
        scope=scope,
        ids=ids,
        file_mode=file_mode,
        mount=tmp_path / "Stick ",
        music_root=tmp_path / "Music",
        present=present,
    )


@pytest.mark.requirement("USBPLAY-10")
def test_playlist_copy_selects_exact_members_in_playlist_order(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    """[if] one playlist is selected [then] only its ordered tracks are planned, [else stop]."""
    plan = _plan(library, tmp_path, scope="playlists", ids=["pl-1"])
    assert tuple(item.track.id for item in plan.items) == ("track-3", "track-1", "track-4")
    assert plan.playlists == (library.playlists[0],)
    for item, n in zip(plan.items, (3, 1, 4), strict=True):
        assert item.source == tmp_path / "Stick " / "Contents" / f"Track {n}.MP3"
        assert item.destination == tmp_path / "Music" / f"Artist {n}" / f"Album {n}" / f"Track {n}.MP3"
        assert item.destination.is_relative_to(tmp_path / "Music")
        assert item.action == "copy"


@pytest.mark.requirement("USBPLAY-10")
def test_present_policy_skips_one_item_and_receives_exact_pairs_once(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    """[if] presence reports a matching file [then] that item is skip_present, [else stop]."""
    calls: list[tuple[Path, Path]] = []

    def present(source: Path, destination: Path) -> bool:
        calls.append((source, destination))
        return source.name == "Track 1.MP3"

    plan = _plan(library, tmp_path, scope="playlists", ids=["pl-1", "pl-1"], present=present)
    assert [item.action for item in plan.items] == ["copy", "skip_present", "copy"]
    assert calls == [(item.source, item.destination) for item in plan.items]


@pytest.mark.requirement("USBPLAY-10")
def test_reference_uses_only_stick_paths(library: StickLibrary, tmp_path: Path) -> None:
    """[if] reference mode is chosen [then] destinations stay on the stick, [else stop]."""
    plan = _plan(library, tmp_path, file_mode="reference", present=_no_presence_check)
    assert len(plan.items) == 5
    for item in plan.items:
        assert item.destination == item.source
        assert item.action == "reference"
        assert not item.destination.is_relative_to(tmp_path / "Music")
    assert plan == plan_stick_import(
        library,
        scope="stick",
        ids=(),
        file_mode="reference",
        mount=tmp_path / "Stick ",
        music_root=tmp_path / "Other",
        present=_no_presence_check,
    )


def test_stick_scope_and_default_copy_mode(library: StickLibrary, tmp_path: Path) -> None:
    plan = plan_stick_import(
        library,
        scope="stick",
        ids=(),
        mount=tmp_path / "Stick ",
        music_root=tmp_path / "Music",
        present=_absent,
    )
    assert tuple(item.track for item in plan.items) == library.tracks
    assert plan.playlists == library.playlists
    assert all(item.action == "copy" for item in plan.items)


def test_track_selection_order_and_deduplication(library: StickLibrary, tmp_path: Path) -> None:
    plan = _plan(library, tmp_path, scope="tracks", ids=["track-5", "track-2", "track-5"])
    assert [item.track.id for item in plan.items] == ["track-5", "track-2"]
    assert plan.playlists == ()


def test_overlapping_playlists_keep_first_occurrence_order(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    plan = _plan(library, tmp_path, scope="playlists", ids=["pl-2", "pl-1", "pl-2"])
    assert [item.track.id for item in plan.items] == ["track-4", "track-2", "track-3", "track-1"]
    assert plan.playlists == (library.playlists[1], library.playlists[0])
    assert plan.playlists[0].track_ids == ("track-4", "track-2", "track-3")
    folder = _plan(library, tmp_path, scope="playlists", ids=["pl-3"])
    assert folder.items == ()
    assert folder.playlists == (library.playlists[2],)


@pytest.mark.parametrize("scope", ["stick", "playlists", "tracks"])
def test_empty_selection(
    library: StickLibrary,
    tmp_path: Path,
    scope: Literal["stick", "playlists", "tracks"],
) -> None:
    empty = replace(library, tracks=(), tracks_by_pdb_id={}, playlists=(), history=())
    assert _plan(empty, tmp_path, scope=scope, present=_no_presence_check) == StickImportPlan((), ())
    if scope != "stick":
        assert _plan(library, tmp_path, scope=scope, present=_no_presence_check).items == ()


@pytest.mark.parametrize(
    "scope,ids,message",
    [
        ("stick", ["track-1"], "ids"),
        ("tracks", ["track-1", "missing"], "missing"),
        ("playlists", ["pl-1", "unknown"], "unknown"),
        ("invalid", [], "scope"),
    ],
)
def test_invalid_selection_fails_before_presence(
    library: StickLibrary,
    tmp_path: Path,
    scope: str,
    ids: list[str],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _plan(library, tmp_path, scope=scope, ids=ids, present=_no_presence_check)  # type: ignore[arg-type]


def test_invalid_mode_and_dangling_membership(library: StickLibrary, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="file mode"):
        _plan(library, tmp_path, file_mode="invalid", present=_no_presence_check)  # type: ignore[arg-type]
    broken = replace(library.playlists[0], track_ids=("track-1", "missing"))
    library = replace(library, playlists=(broken,))
    for scope in ("stick", "playlists"):
        with pytest.raises(ValueError, match="missing"):
            _plan(
                library, tmp_path, scope=scope, ids=["pl-1"] if scope == "playlists" else (), present=_no_presence_check
            )


def test_export_paths_and_metadata_are_lexical(library: StickLibrary, tmp_path: Path) -> None:
    track = replace(library.tracks[0], artist="../Artist:", album="Album/Name. ")
    library = replace(library, tracks=(track,), playlists=())
    plan = _plan(library, tmp_path)
    assert plan.items[0].destination == tmp_path / "Music" / ".._Artist_" / "Album_Name" / "Track 1.MP3"
    relative = replace(library, tracks=(replace(track, file_path=track.file_path.lstrip("/")),))
    assert _plan(relative, tmp_path).items[0].source == plan.items[0].source
    missing = replace(library, tracks=(replace(track, artist=None, album=""),))
    assert _plan(missing, tmp_path).items[0].destination == (
        tmp_path / "Music" / "Unknown Artist" / "Unknown Album" / "Track 1.MP3"
    )


@pytest.mark.parametrize(
    "file_path",
    [
        "",
        "/",
        ".",
        "/Contents/",
        "/Contents/.",
        "/../song.mp3",
        "/Contents/../song.mp3",
        "/Contents/bad\x00.mp3",
        r"Contents\song.mp3",
        "C:/song.mp3",
        "/C:/song.mp3",
        "/Contents/bad?.mp3",
        "/Contents/NUL.mp3",
        "/Contents/song.mp3.",
        "/Contents/song.mp3 ",
        "/Contents/bad\n.mp3",
    ],
)
def test_unsafe_export_path_is_rejected(
    library: StickLibrary,
    tmp_path: Path,
    file_path: str,
) -> None:
    library = replace(library, tracks=(replace(library.tracks[0], file_path=file_path),), playlists=())
    with pytest.raises(ValueError, match=r"path|filename"):
        _plan(library, tmp_path, present=_no_presence_check)


def test_callback_failure_propagates(library: StickLibrary, tmp_path: Path) -> None:
    def failed(source: Path, destination: Path) -> bool:
        raise RuntimeError("hash check failed")

    with pytest.raises(RuntimeError, match="hash check failed"):
        _plan(library, tmp_path, present=failed)


def test_planning_is_repeatable_and_does_not_mutate_or_create_files(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    before = replace(library)
    assert _plan(library, tmp_path) == _plan(library, tmp_path)
    assert library == before
    assert list(tmp_path.iterdir()) == []


def test_reference_does_not_compute_metadata_destinations(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    track = replace(library.tracks[0], artist="NUL", album="bad\x00album")
    library = replace(library, tracks=(track,), playlists=())
    plan = _plan(library, tmp_path, file_mode="reference", present=_no_presence_check)
    assert plan.items[0].destination == plan.items[0].source
    with pytest.raises(ValueError, match="path component"):
        _plan(library, tmp_path, present=_no_presence_check)
