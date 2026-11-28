"""[if] a stick plan runs [then] copies are verified and the stick is untouched, [else stop]."""

import shutil
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO, cast

import pytest

from apps.shared.hashing import sha256_file
from apps.sync.usb import stick_import_copy as copier
from apps.sync.usb.stick_import_plan import StickImportAction, StickImportPlan, plan_stick_import
from apps.sync.usb.stick_model import StickLibrary, StickTrack

pytestmark = pytest.mark.requirement("USBPLAY-10")


@pytest.fixture
def library(tmp_path: Path) -> StickLibrary:
    """Synthesized metadata and distinct binary payloads, never canonical audio fixtures."""
    tracks = tuple(
        StickTrack(
            id=f"track-{n}",
            pdb_id=n,
            title=f"Track {n}",
            artist="Artist",
            album="Album",
            genre=None,
            key=None,
            bpm=None,
            duration_s=None,
            rating=0,
            play_count=0,
            file_path=f"/Contents/{n}.mp3",
            analyze_path=None,
            artwork_id=0,
            artwork_path=None,
            date_added=None,
        )
        for n in range(3)
    )
    for track in tracks:
        source = tmp_path / "stick" / track.file_path.lstrip("/")
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(bytes([track.pdb_id, 0, 255]) * (track.pdb_id + 1))
    return StickLibrary("synthetic", tracks, {t.pdb_id: t for t in tracks}, (), (), 0, 0, 0, 0)


def _plan(library: StickLibrary, tmp_path: Path, *, reference: bool = False) -> StickImportPlan:
    return plan_stick_import(
        library,
        scope="stick",
        ids=(),
        file_mode="reference" if reference else "copy",
        mount=tmp_path / "stick",
        music_root=tmp_path / "music",
        present=copier.same_file,
    )


def _snapshot(root: Path) -> dict[str, tuple[int, int, str | None]]:
    return {
        str(path.relative_to(root)): (
            path.stat().st_size,
            path.stat().st_mtime_ns,
            sha256_file(path) if path.is_file() else None,
        )
        for path in (root, *root.rglob("*"))
    }


@pytest.mark.requirement("USBPLAY-08")
def test_verified_copy_and_replanned_import_leave_stick_untouched(
    library: StickLibrary,
    tmp_path: Path,
) -> None:
    """[if] three tracks import twice [then] copies match and the stick stays intact, [else stop]."""
    mount = tmp_path / "stick"
    before = _snapshot(mount)
    plan = _plan(library, tmp_path)
    progress: list[copier.CopyProgress] = []
    report = copier.copy_plan(plan, mount=mount, on_progress=progress.append)
    assert (report.copied, report.skipped, report.failed) == (3, 0, ())
    assert [sha256_file(item.destination) for item in plan.items] == [sha256_file(item.source) for item in plan.items]
    assert [event.item for event in progress] == list(plan.items)
    assert [(event.completed, event.total, event.status, event.reason) for event in progress] == [
        (n, 3, "copied", None) for n in range(1, 4)
    ]
    assert _snapshot(mount) == before
    music_before = _snapshot(tmp_path / "music")
    second = _plan(library, tmp_path)
    assert [item.action for item in second.items] == ["skip_present"] * 3
    progress.clear()
    report = copier.copy_plan(second, mount=mount, on_progress=progress.append)
    assert (report.copied, report.skipped, report.failed) == (0, 3, ())
    assert [event.status for event in progress] == ["skipped"] * 3
    assert _snapshot(tmp_path / "music") == music_before
    assert _snapshot(mount) == before
    assert not list((tmp_path / "music").rglob("*.part"))


def test_presence_compares_real_sizes_and_hashes(tmp_path: Path) -> None:
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.write_bytes(b"abc")
    assert not copier.same_file(source, destination)
    for payload, expected in [(b"ab", False), (b"abd", False), (b"abc", True)]:
        destination.write_bytes(payload)
        assert copier.same_file(source, destination) is expected
    destination.unlink()
    destination.mkdir()
    assert not copier.same_file(source, destination)
    source.unlink()
    with pytest.raises(FileNotFoundError):
        copier.same_file(source, destination)


def test_presence_checks_size_before_hash_and_propagates_read_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.write_bytes(b"abc")
    destination.write_bytes(b"ab")

    def unreadable(_path: Path) -> str:
        raise PermissionError("unreadable")

    monkeypatch.setattr(copier, "sha256_file", unreadable)
    assert not copier.same_file(source, destination)
    destination.write_bytes(b"abc")
    with pytest.raises(PermissionError, match="unreadable"):
        copier.same_file(source, destination)
    monkeypatch.setattr(copier, "sha256_file", lambda path: unreadable(path) if path == destination else "hash")
    with pytest.raises(PermissionError, match="unreadable"):
        copier.same_file(source, destination)


@pytest.mark.parametrize("failure", ["missing", "unreadable", "outside", "directory"])
def test_source_failure_is_recorded_and_later_items_copy(
    library: StickLibrary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    plan = _plan(library, tmp_path)
    first = plan.items[0]
    if failure == "missing":
        first.source.unlink()
    elif failure == "unreadable":
        original_hash = copier.sha256_file

        def source_hash(path: Path) -> str:
            if path == first.source:
                raise PermissionError("source unreadable")
            return original_hash(path)

        monkeypatch.setattr(copier, "sha256_file", source_hash)
    elif failure == "outside":
        outside = tmp_path / "outside.mp3"
        outside.write_bytes(b"outside")
        first = replace(first, source=outside)
    elif failure == "directory":
        first = replace(first, source=first.source.parent)
    plan = replace(plan, items=(first, *plan.items[1:]))
    events: list[copier.CopyProgress] = []
    report = copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=events.append)
    assert (report.copied, report.skipped, len(report.failed)) == (2, 0, 1)
    assert (report.failed[0].source, report.failed[0].destination) == (first.source, first.destination)
    assert report.failed[0].reason
    assert [event.status for event in events] == ["failed", "copied", "copied"]
    assert events[0].reason == report.failed[0].reason
    assert not first.destination.exists()
    assert all(item.destination.exists() for item in plan.items[1:])
    assert not list(tmp_path.rglob("*.part"))


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"creating symlinks is unavailable on this filesystem: {exc}")


@pytest.mark.parametrize("looped_path", ["source", "destination"])
def test_symlink_loop_fails_one_item_and_later_items_copy(
    library: StickLibrary,
    tmp_path: Path,
    looped_path: str,
) -> None:
    plan = _plan(library, tmp_path)
    loop = tmp_path / "stick" / "loop"
    _symlink(loop, loop)
    if looped_path == "source":
        first = replace(plan.items[0], source=loop)
    elif looped_path == "destination":
        first = replace(plan.items[0], destination=loop)
    plan = replace(plan, items=(first, *plan.items[1:]))
    events: list[copier.CopyProgress] = []

    report = copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=events.append)

    assert (report.copied, report.skipped, len(report.failed)) == (2, 0, 1)
    failure = report.failed[0]
    assert (failure.source, failure.destination) == (first.source, first.destination)
    assert str(loop) in failure.reason
    assert "RuntimeError" in failure.reason or "OSError" in failure.reason
    assert [event.status for event in events] == ["failed", "copied", "copied"]
    assert events[0].reason == failure.reason
    assert all(sha256_file(item.destination) == sha256_file(item.source) for item in plan.items[1:])
    assert not list(tmp_path.rglob("*.part"))


def test_unexpected_runtime_error_propagates(
    library: StickLibrary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(library, tmp_path)
    events: list[copier.CopyProgress] = []

    def broken_hash(_path: Path) -> str:
        raise RuntimeError("unexpected hashing bug")

    monkeypatch.setattr(copier, "sha256_file", broken_hash)
    with pytest.raises(RuntimeError, match="unexpected hashing bug"):
        copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=events.append)
    assert events == []
    assert not (tmp_path / "music").exists()


@pytest.mark.requirement("USBPLAY-08")
@pytest.mark.parametrize("kind", ["child", "mount", "traversal", "parent_link", "final_link"])
def test_destination_on_stick_is_refused_before_any_writes(
    library: StickLibrary,
    tmp_path: Path,
    kind: str,
) -> None:
    """[if] a destination resolves onto the stick [then] it is refused untouched, [else stop]."""
    mount = tmp_path / "stick"
    plan = _plan(library, tmp_path)
    destination = mount / "new" / "track.mp3"
    if kind == "mount":
        destination = mount
    elif kind == "traversal":
        destination = tmp_path / "music" / ".." / "stick" / "track.mp3"
    elif kind == "parent_link":
        _symlink(tmp_path / "music", mount)
        destination = tmp_path / "music" / "new" / "track.mp3"
        # Keep the later items independent of the unsafe music root.
        plan = replace(plan, items=tuple(replace(i, destination=tmp_path / "safe" / i.source.name) for i in plan.items))
    elif kind == "final_link":
        destination = tmp_path / "link.mp3"
        _symlink(destination, plan.items[0].source)
    first = replace(plan.items[0], destination=destination)
    plan = replace(plan, items=(first, *plan.items[1:]))
    before = _snapshot(mount)
    report = copier.copy_plan(plan, mount=mount, on_progress=lambda _event: None)
    assert report.copied == 2
    assert len(report.failed) == 1
    assert report.failed[0].destination == destination
    assert "mount" in report.failed[0].reason
    assert _snapshot(mount) == before
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize("failure", ["partial", "size", "hash", "replace", "source_change"])
def test_failed_copy_preserves_existing_destination_and_cleans_temp(
    library: StickLibrary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    plan = _plan(library, tmp_path)
    first = plan.items[0]
    first.destination.parent.mkdir(parents=True)
    first.destination.write_bytes(b"previous destination")
    original_copy = shutil.copyfileobj
    calls = 0

    def copy_bytes(source: BinaryIO, destination: BinaryIO) -> None:
        nonlocal calls
        calls += 1
        if calls == 1 and failure == "partial":
            destination.write(b"partial")
            raise OSError("interrupted write")
        if calls == 1 and failure in {"size", "hash"}:
            payload = source.read()
            destination.write(payload[:-1] if failure == "size" else bytes([123]) * len(payload))
        else:
            original_copy(source, destination)
        if calls == 1 and failure == "source_change":
            first.source.write_bytes(b"changed source")

    monkeypatch.setattr(copier.shutil, "copyfileobj", copy_bytes)
    original_replace = copier.os.replace

    def publish(source: Path, destination: Path) -> None:
        if destination == first.destination and failure == "replace":
            raise PermissionError("replacement denied")
        original_replace(source, destination)

    monkeypatch.setattr(copier.os, "replace", publish)
    report = copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=lambda _event: None)
    assert (report.copied, len(report.failed)) == (2, 1)
    assert report.failed[0].source == first.source
    assert report.failed[0].reason
    assert first.destination.read_bytes() == b"previous destination"
    assert all(sha256_file(i.source) == sha256_file(i.destination) for i in plan.items[1:])
    assert not list(tmp_path.rglob("*.part"))


def test_empty_reference_and_callback_failure(library: StickLibrary, tmp_path: Path) -> None:
    mount = tmp_path / "stick"
    before = _snapshot(mount)
    events: list[copier.CopyProgress] = []
    report = copier.copy_plan(StickImportPlan((), ()), mount=mount, on_progress=events.append)
    assert (report.copied, report.skipped, report.failed, events) == (0, 0, (), [])
    plan = _plan(library, tmp_path, reference=True)
    report = copier.copy_plan(plan, mount=mount, on_progress=events.append)
    assert (report.copied, report.skipped, report.failed) == (0, 3, ())
    assert len(events) == 3
    assert all(event.status == "skipped" for event in events)
    assert not (tmp_path / "music").exists()
    assert _snapshot(mount) == before
    events.clear()

    def failed_callback(event: copier.CopyProgress) -> None:
        events.append(event)
        raise RuntimeError("callback failed")

    with pytest.raises(RuntimeError, match="callback failed"):
        copier.copy_plan(_plan(library, tmp_path), mount=mount, on_progress=failed_callback)
    assert len(events) == 1
    assert events[0].status == "copied"
    assert not list(tmp_path.rglob("*.part"))


def test_unsupported_action_is_an_explicit_failure(library: StickLibrary, tmp_path: Path) -> None:
    plan = _plan(library, tmp_path)
    item = replace(plan.items[0], action=cast(StickImportAction, "unexpected"))
    report = copier.copy_plan(replace(plan, items=(item,)), mount=tmp_path / "stick", on_progress=lambda _event: None)
    assert report.copied == report.skipped == 0
    assert len(report.failed) == 1
    assert "action" in report.failed[0].reason
    assert not (tmp_path / "music").exists()


def test_cleanup_failure_is_reported_with_the_original_failure(
    library: StickLibrary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(library, tmp_path)
    original_unlink = Path.unlink

    def failed_write(_source: BinaryIO, destination: BinaryIO) -> None:
        destination.write(b"partial")
        raise OSError("write interrupted")

    def failed_cleanup(path: Path, *, missing_ok: bool = False) -> None:
        if path.suffix == ".part":
            raise PermissionError("cleanup denied")
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(copier.shutil, "copyfileobj", failed_write)
    monkeypatch.setattr(Path, "unlink", failed_cleanup)
    report = copier.copy_plan(plan, mount=tmp_path / "stick", on_progress=lambda _event: None)
    assert report.copied == 0
    assert len(report.failed) == 3
    assert all(
        "write interrupted" in failure.reason and "cleanup denied" in failure.reason for failure in report.failed
    )
    leftovers = list(tmp_path.rglob("*.part"))
    assert len(leftovers) == 3
    for path in leftovers:
        original_unlink(path)


def test_changed_destination_parent_is_refused_before_publish(
    library: StickLibrary,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plan = _plan(library, tmp_path)
    first = plan.items[0]
    moved = tmp_path / "moved"
    original_hash = copier.sha256_file

    def move_parent_after_verification(path: Path) -> str:
        digest = original_hash(path)
        if path.suffix == ".part":
            first.destination.parent.rename(moved)
            _symlink(first.destination.parent, moved)
        return digest

    monkeypatch.setattr(copier, "sha256_file", move_parent_after_verification)
    report = copier.copy_plan(replace(plan, items=(first,)), mount=tmp_path / "stick", on_progress=lambda _event: None)
    assert report.copied == 0
    assert len(report.failed) == 1
    assert "changed" in report.failed[0].reason
    assert not first.destination.exists()
    assert not list(moved.rglob("*.part"))
