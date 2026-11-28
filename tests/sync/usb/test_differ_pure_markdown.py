"""File helpers, legacy markdown formatters, reports, and diff_pair_cli.

[if] pure differ markdown and CLI paths run [then] formatting outputs hold, [else stop].
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from apps.sync.usb.pioneer import differ

pytestmark = pytest.mark.requirement("CAT-06")

from .test_differ_pure_support import _snap

# --------------------------------------------------------------------------- #
# File helpers — _head_hex, _sha256, _relative_files
# --------------------------------------------------------------------------- #


def test_head_hex_returns_first_n_bytes_as_hex(tmp_path: Path) -> None:
    f = tmp_path / "a.bin"
    f.write_bytes(b"hello world!")
    assert differ._head_hex(f, n=5) == b"hello".hex()


def test_sha256_matches_stdlib(tmp_path: Path) -> None:
    f = tmp_path / "a.bin"
    data = b"lorem ipsum dolor sit amet"
    f.write_bytes(data)
    assert differ._sha256(f) == hashlib.sha256(data).hexdigest()


def test_relative_files_skips_dotunderscore_and_dirs(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "._ignored").write_text("skip")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.txt").write_text("y")
    rels = differ._relative_files(tmp_path)
    assert Path("a.txt") in rels
    assert Path("sub/b.txt") in rels
    assert Path("._ignored") not in rels


# --------------------------------------------------------------------------- #
# Legacy markdown helpers
# --------------------------------------------------------------------------- #


def test_fmt_set_delta_truncates_at_limit() -> None:
    many = [Path(f"/x/file-{i}.txt") for i in range(25)]
    lines = differ._fmt_set_delta("X", many, [], limit=3)
    blob = "\n".join(lines)
    assert "Only in A: **25**" in blob
    assert "+22 more" in blob  # 25 - 3


def test_fmt_set_delta_empty_sides() -> None:
    lines = differ._fmt_set_delta("X", [], [])
    blob = "\n".join(lines)
    assert "Only in A: **0**" in blob
    assert "Only in B: **0**" in blob


def test_diff_onelibrary_markdown_includes_row_table() -> None:
    left = _snap(
        path="/a/exportLibrary.db",
        rows={"content": 10, "playlist": 2},
        playlists=("a", "b"),
    )
    right = _snap(
        path="/b/exportLibrary.db",
        rows={"content": 11, "playlist": 3},
        playlists=("a", "b", "c"),
    )
    out = "\n".join(differ._diff_onelibrary_markdown(left, right, 100, "deadbeef", 100, "deadbeef"))
    assert "Row counts" in out
    assert "| `content` |" in out
    assert "Playlists: A=2, B=3" in out
    assert "Added in B" in out


def test_diff_onelibrary_markdown_surfaces_errors() -> None:
    left = _snap(error="A broke")
    right = _snap(error="B broke")
    out = "\n".join(differ._diff_onelibrary_markdown(left, right, 0, "00", 0, "00"))
    assert "A could not be fully opened" in out
    assert "B could not be fully opened" in out


def test_diff_pdb_table_row_for_missing_files(tmp_path: Path) -> None:
    """``_diff_pdb`` emits a '(missing)' cell when a PDB is absent."""
    (tmp_path / "a-root" / "rekordbox").mkdir(parents=True)
    (tmp_path / "b-root" / "rekordbox").mkdir(parents=True)
    # Only A has export.pdb. B missing → '(missing)' cell.
    (tmp_path / "a-root" / "rekordbox" / "export.pdb").write_bytes(b"pdb")
    out = "\n".join(differ._diff_pdb(tmp_path / "a-root", tmp_path / "b-root"))
    assert "(missing)" in out
    assert "export.pdb" in out


def test_diff_pdb_equal_files_render_checkmark(tmp_path: Path) -> None:
    for root in ("a", "b"):
        (tmp_path / root / "rekordbox").mkdir(parents=True)
        (tmp_path / root / "rekordbox" / "export.pdb").write_bytes(b"payload-x")
        (tmp_path / root / "rekordbox" / "exportExt.pdb").write_bytes(b"payload-y")
    out = "\n".join(differ._diff_pdb(tmp_path / "a", tmp_path / "b"))
    assert "✅" in out


def test_diff_anlz_skips_when_usbanlz_missing(tmp_path: Path) -> None:
    out = "\n".join(differ._diff_anlz(tmp_path / "a", tmp_path / "b"))
    assert "Skipped" in out


def test_diff_anlz_notes_no_common_dirs(tmp_path: Path) -> None:
    (tmp_path / "a" / "USBANLZ").mkdir(parents=True)
    (tmp_path / "b" / "USBANLZ").mkdir(parents=True)
    out = "\n".join(differ._diff_anlz(tmp_path / "a", tmp_path / "b"))
    assert "No common ANLZ0000.DAT" in out


# --------------------------------------------------------------------------- #
# build_report
# --------------------------------------------------------------------------- #


def test_build_report_falls_back_when_onelibrary_missing(tmp_path: Path) -> None:
    """With no exportLibrary.db on either side, build_report still runs.

    Ensures the fallback branch (lines 679-685 in the module) is hit.
    """
    a = tmp_path / "a"
    b = tmp_path / "b"
    (a / "rekordbox").mkdir(parents=True)
    (b / "rekordbox").mkdir(parents=True)
    # Drop a file in each root so _relative_files yields non-empty sets.
    (a / "marker.txt").write_text("A")
    (b / "marker.txt").write_text("B")
    report = differ.build_report(a, b, title="smoke")
    assert "# smoke" in report
    assert "File presence" in report
    assert "exportLibrary.db" in report
    # Missing-OneLibrary fallback line is present.
    assert "A present: False" in report or "B present: False" in report


# --------------------------------------------------------------------------- #
# diff_pair_cli
# --------------------------------------------------------------------------- #


def test_diff_pair_cli_writes_output_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    (a / "rekordbox").mkdir(parents=True)
    (b / "rekordbox").mkdir(parents=True)
    out = tmp_path / "report.md"
    rc = differ.diff_pair_cli(["--a", str(a), "--b", str(b), "--out", str(out), "--title", "t"])
    assert rc == 0
    assert out.is_file()
    assert out.read_text(encoding="utf-8").startswith("# t\n")


def test_diff_pair_cli_writes_stdout_when_no_out(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    (a / "rekordbox").mkdir(parents=True)
    (b / "rekordbox").mkdir(parents=True)
    rc = differ.diff_pair_cli(["--a", str(a), "--b", str(b)])
    assert rc == 0
    assert "# USB export diff" in capsys.readouterr().out
