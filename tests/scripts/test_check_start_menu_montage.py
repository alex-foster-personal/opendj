"""scripts/check_start_menu_montage.py: the built SPA references the montage and carries the committed one.

[if] a build or an installed app references a montage file it does not carry [then] the check fails, [else stop].
[if] a carried montage file differs from the committed SHA256SUMS [then] the check fails, [else stop].
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts.check_start_menu_montage import PINS_FILE, SPA_BUILD_IN_PAYLOAD, check_build, main, read_pins

pytestmark = [pytest.mark.requirement("PERFMODE-17224"), pytest.mark.requirement("PERFMODE-17244")]

CHUNK = b'const B=[{src:"/start-menu-montage/montage.mp4",type:"video/mp4"},{src:"/start-menu-montage/montage.webm",type:"video/webm"}];'


def _build(root: Path, *, chunk: bytes = CHUNK, files: dict[str, bytes] | None = None) -> Path:
    (root / "_app/immutable/chunks").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html>")
    (root / "_app/immutable/chunks/StartMenu.js").write_bytes(chunk)
    for rel, data in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


BOTH = {"start-menu-montage/montage.mp4": b"mp4", "start-menu-montage/montage.webm": b"webm"}


def test_build_with_both_files_passes(tmp_path: Path) -> None:
    """[if] both referenced files are in the build [then] it passes, [else stop]."""
    assert check_build(_build(tmp_path, files=BOTH), require_asset=True).ok


def test_build_without_files_skips_only_for_hot_fix_staging(tmp_path: Path) -> None:
    """[if] a build has no montage files [then] it fails, unless the hot fix stages it with require_asset=False, [else stop]."""
    build = _build(tmp_path)
    assert check_build(build, require_asset=False).ok
    assert not check_build(build, require_asset=True).ok


def test_one_missing_or_empty_file_fails(tmp_path: Path) -> None:
    """[if] one referenced file is missing or empty [then] it fails even when not required, [else stop]."""
    build = _build(tmp_path, files={"start-menu-montage/montage.mp4": b"mp4", "start-menu-montage/montage.webm": b""})
    result = check_build(build, require_asset=False)
    assert not result.ok
    assert any("montage.webm" in line for line in result.lines)


def test_menu_that_no_longer_references_the_montage_fails(tmp_path: Path) -> None:
    """[if] no built chunk references /start-menu-montage/ [then] it fails, [else stop]."""
    assert not check_build(_build(tmp_path, chunk=b"const B=[];", files=BOTH), require_asset=False).ok


def _pins(files: dict[str, bytes]) -> dict[str, str]:
    return {rel.rsplit("/", 1)[1]: hashlib.sha256(data).hexdigest() for rel, data in files.items()}


def test_pinned_files_pass_and_a_different_montage_fails(tmp_path: Path) -> None:
    """[if] a build carries a montage other than the committed one [then] it fails naming the file, [else stop]."""
    assert check_build(_build(tmp_path / "a", files=BOTH), pins=_pins(BOTH)).ok
    other = {**BOTH, "start-menu-montage/montage.mp4": b"an own-library montage"}
    result = check_build(_build(tmp_path / "b", files=other), pins=_pins(BOTH))
    assert not result.ok
    assert any("montage.mp4 is not the committed montage" in line for line in result.lines)


def test_committed_pins_name_both_files() -> None:
    """[if] SHA256SUMS beside the committed montage lacks either file [then] broken, [else stop]."""
    pins = read_pins(PINS_FILE)
    assert set(pins) == {"montage.mp4", "montage.webm"}
    for name, digest in pins.items():
        assert hashlib.sha256((PINS_FILE.parent / name).read_bytes()).hexdigest() == digest


def test_build_mode_fails_without_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a built SPA lacks the montage [then] --build fails, [else stop]."""
    assert main(["--build", str(_build(tmp_path))]) == 1
    assert "[FAIL]" in capsys.readouterr().out


def test_app_mode_requires_the_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] an installed app lacks the montage [then] --app fails, [else stop]."""
    app = tmp_path / "Open DJ.app"
    _build(app / SPA_BUILD_IN_PAYLOAD)
    assert main(["--app", str(app)]) == 1
    assert "[FAIL]" in capsys.readouterr().out
