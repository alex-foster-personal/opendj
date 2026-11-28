"""Pure classify, role, and hide-reason cases for USB volumes."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.webui.server.routes import usb_volumes as usb_mod
from apps.webui.server.routes.usb_volumes import (
    classify_mount,
    classify_role,
    hide_reason_for,
)

pytest_plugins = ["tests.webui.usb_volumes_test_support"]

# ----- classify -----------------------------------------------------------


def test_classify_rekordbox_pioneer(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    (root / "PIONEER").mkdir(parents=True)
    assert classify_mount(root) == "rekordbox"


def test_classify_rekordbox_folder(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    (root / "rekordbox").mkdir(parents=True)
    assert classify_mount(root) == "rekordbox"


def test_classify_djay(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    (root / "djay").mkdir(parents=True)
    assert classify_mount(root) == "djay"


def test_classify_music_audio_file(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    root.mkdir()
    (root / "track.mp3").write_bytes(b"x")
    assert classify_mount(root) == "music"


def test_classify_music_nested_one_level(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    (root / "Music").mkdir(parents=True)
    (root / "Music" / "song.flac").write_bytes(b"x")
    assert classify_mount(root) == "music"


def test_classify_unknown_empty(tmp_path: Path) -> None:
    root = tmp_path / "STICK"
    root.mkdir()
    (root / "readme.txt").write_text("hi", encoding="utf-8")
    assert classify_mount(root) == "unknown"


def test_classify_missing_path(tmp_path: Path) -> None:
    assert classify_mount(tmp_path / "nope") == "unknown"


def test_volume_out_carries_rekordbox_export_flags() -> None:
    """[if] scan found both export files [then] GET /volumes carries has_pdb and has_onelibrary, [else stop]."""
    vol = usb_mod.UsbVolume(
        id="vol:00000000-0000-0000-0000-000000000001",
        name="GIG",
        mount_path="/Volumes/GIG",
        kind="rekordbox",
        role="usb_stick",
        has_pdb=True,
        has_onelibrary=True,
    )
    out = usb_mod._to_out(vol)
    assert out.has_pdb is True
    assert out.has_onelibrary is True


def test_skip_system_volume_names() -> None:
    assert usb_mod._skip_volume_name("Macintosh HD") is True
    assert usb_mod._skip_volume_name(".timemachine") is True
    assert usb_mod._skip_volume_name("com.apple.TimeMachine.localsnapshots") is True
    assert usb_mod._skip_volume_name("MYUSB") is False


def test_classify_role_usb_removable_vs_fixed() -> None:
    assert classify_role(protocol="USB", removable=True, has_dj_export=False, internal=False) == "usb_stick"
    assert classify_role(protocol="USB", removable=False, has_dj_export=False, internal=False) == "mounted_drive"
    assert classify_role(protocol="USB", removable=False, has_dj_export=True, internal=False) == "usb_stick"
    assert classify_role(protocol="Disk Image", removable=True, has_dj_export=True) == "disk_image", (
        "if a disk image with PIONEER/ becomes a stick then the dmg fold is broken"
    )
    assert (
        classify_role(protocol="Thunderbolt", removable=False, has_dj_export=True, internal=False) == "mounted_drive"
    ), "if a non-USB fixed drive becomes a stick then the promotion leaked off USB"


def test_music_kind_survives_missing_diskutil_metadata() -> None:
    """classify_role(protocol=None, removable=None) falls to "other"; when
    classify_mount() still proved music content, that must not be hidden
    behind a metadata gap that never asserted the volume is non-usb."""
    unclassifiable = usb_mod.UsbVolume(
        id="path:MYSTERY",
        name="MYSTERY",
        mount_path="/Volumes/MYSTERY",
        kind="music",
        role="other",
        protocol=None,
        removable=None,
    )
    out = usb_mod._to_out(unclassifiable)
    assert out.is_music is True
    assert out.hide_reason is None


def test_music_kind_stays_hidden_for_a_known_non_usb_role() -> None:
    """A role of "other" backed by an actual known protocol (just not one
    that maps to usb_stick/mounted_drive/disk_image) is a real non-usb bus,
    not a metadata gap, so it must stay hidden even if it contains audio."""
    known_other_bus = usb_mod.UsbVolume(
        id="path:THUNDER",
        name="THUNDER",
        mount_path="/Volumes/THUNDER",
        kind="music",
        role="other",
        protocol="Thunderbolt",
        removable=None,
    )
    out = usb_mod._to_out(known_other_bus)
    assert out.is_music is False


def test_hide_reason_tags() -> None:
    assert hide_reason_for("mounted_drive", protocol="USB") == "not-usb(mounted drive - USB)"
    assert hide_reason_for("disk_image", name="GitHub Copilot") == "not-usb(disk image - copilot)"
    assert hide_reason_for("usb_stick") is None
