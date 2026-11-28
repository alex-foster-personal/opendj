"""The weekday checksum guard also reads private-path-redacted fragments (#11786 item 3).

[if] a fragment's date carries the wrong weekday and the guard does not name that fragment [then] fragment dates go unchecked, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import requirements_weekday_checksum as rwc

pytestmark = pytest.mark.requirement("REQHYG-15923")


def _fragment(directory: Path, name: str, date_text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(f"- [x] **FOO-15717** ({date_text}, issue #1): shipped.\n", encoding="utf-8")
    return path


def test_a_wrong_weekday_in_a_fragment_is_one_mismatch_naming_it(tmp_path: Path) -> None:
    """[if] a fragment reads (Tue 13 Nov 2026) [then] scan_fragments returns one mismatch naming the fragment, date and Friday, [else stop]."""
    path = _fragment(tmp_path, "FOO-15717.md", "Tue 13 Nov 2026")
    mismatches = rwc.scan_fragments(tmp_path)
    assert len(mismatches) == 1
    m = mismatches[0]
    assert (m.path, m.written, m.expected_weekday) == (path, "Tue 13 Nov 2026", "Fri")
    assert str(path) in rwc.format_mismatch(m)
    assert "Friday" in rwc.format_mismatch(m)


def test_a_right_weekday_or_only_a_readme_is_clean(tmp_path: Path) -> None:
    """[if] a fragment reads (Fri 13 Nov 2026), or the only file is README.md [then] no mismatch is returned, [else stop]."""
    _fragment(tmp_path / "good", "FOO-15717.md", "Fri 13 Nov 2026")
    assert rwc.scan_fragments(tmp_path / "good") == []
    _fragment(tmp_path / "readme", "README.md", "Tue 13 Nov 2026")
    assert rwc.scan_fragments(tmp_path / "readme") == []


def test_check_fails_on_a_fragment_only_mismatch_and_prints_its_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] main --check runs on a tree whose only mismatch is in a fragment [then] it exits 1 and prints that fragment's path, [else stop]."""
    requirements = tmp_path / "REQUIREMENTS.md"
    requirements.write_text("- [x] **FOO-01** (Fri 13 Nov 2026): fine.\n", encoding="utf-8")
    fragment = _fragment(tmp_path / "requirements.d", "FOO-15717.md", "Tue 13 Nov 2026")
    monkeypatch.setattr(rwc, "REQUIREMENTS", requirements)
    monkeypatch.setattr(rwc, "FRAGMENTS", tmp_path / "requirements.d")
    monkeypatch.setattr(rwc, "KNOWN_WEEKDAY_MISMATCHES", frozenset())
    assert rwc.main(["--check"]) == 1
    assert str(fragment) in capsys.readouterr().out
