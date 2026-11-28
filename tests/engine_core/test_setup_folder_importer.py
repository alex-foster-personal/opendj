"""run_folder_import progress and refusal contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.engine_core.setup import detect, importer
from apps.engine_core.setup import record
from apps.shared import fs_access
from tests.engine_core.availability_test_support import data_dir  # noqa: F401
from tests.engine_core.setup_folder_test_support import (  # noqa: F401
    _CAN_TEST_PERMISSION_DENIAL,
    _emit_sink,
    library,
    unreadable,
)

# ----- the importer -------------------------------------------------------


def test_run_folder_import_reports_progress_and_records_the_outcome(library: Path, data_dir: Path) -> None:
    sink, emit = _emit_sink()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[library])
    assert outcome.tracks_written == 3
    assert outcome.tracks_without_analysis == 3
    messages = [message for _, message in sink]
    detect_lines = [message for message in messages if message.startswith("detect:")]
    assert detect_lines == [
        "detect: preparing folder import",
        "detect: loading filesystem access",
        "detect: loading state database",
        "detect: loading folder ingest",
        "detect: loading state writer",
        "detect: probing 1 folder(s)",
        "detect: checking 1 folder(s)",
    ]
    progresses = [progress for progress, _ in sink]
    assert progresses == sorted(progresses)
    assert progresses[-1] == pytest.approx(1.0)

    saved = record.read(data_dir)
    assert saved.last_import is not None
    assert saved.last_import["kind"] == "folder"
    assert saved.last_import["tracks_without_analysis"] == 3


@pytest.mark.skipif(
    not _CAN_TEST_PERMISSION_DENIAL,
    reason="platform cannot create a real chmod-based permission denial",
)
def test_a_wholly_denied_import_refuses_with_the_access_code(unreadable: Path, data_dir: Path) -> None:
    _sink, emit = _emit_sink()
    with pytest.raises(importer.SetupImportError) as caught:
        importer.run_folder_import(data_dir, emit=emit, roots=[unreadable])
    assert caught.value.code == detect.CODE_ACCESS_DENIED
    assert "System Settings" in str(caught.value)


def test_a_missing_folder_refuses_rather_than_importing_nothing(tmp_path: Path, data_dir: Path) -> None:
    _sink, emit = _emit_sink()
    with pytest.raises(importer.SetupImportError) as caught:
        importer.run_folder_import(data_dir, emit=emit, roots=[tmp_path / "not-here"])
    assert caught.value.code == detect.CODE_REKORDBOX_NOT_FOUND


def test_a_folder_that_answers_with_an_error_refuses_rather_than_importing_nothing(
    tmp_path: Path, data_dir: Path
) -> None:
    """A root whose late answer is an error must not record a zero-track success (Codex P1 on #6825)."""
    not_a_folder = tmp_path / "notes.txt"
    not_a_folder.write_text("x")
    _sink, emit = _emit_sink()
    with pytest.raises(importer.SetupImportError) as caught:
        importer.run_folder_import(data_dir, emit=emit, roots=[not_a_folder])
    assert caught.value.code == detect.CODE_REKORDBOX_NOT_FOUND
    assert "not a directory" in str(caught.value)

    # Beside one readable folder, the broken root does not stop the import,
    # but it is reported as not read rather than dropped (Codex P1 on #6825).
    empty = tmp_path / "empty"
    empty.mkdir()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[empty, not_a_folder])
    assert outcome.files_seen == 0
    assert outcome.unreadable_roots == [str(not_a_folder)]


def test_rekordbox_import_reports_music_roots_with_no_answer_as_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Done screen must not drop a root still on its dialog (Codex P1 on #6825)."""
    waiting = fs_access._no_answer(tmp_path / "Desktop", 2.0, present=True)
    unchecked = fs_access._no_answer(tmp_path / "Movies", 2.0, present=None)
    readable = fs_access.probe_readable(tmp_path)
    missing = fs_access.probe_readable(tmp_path / "Documents")
    monkeypatch.setattr(detect, "music_root_access", lambda: [readable, waiting, unchecked, missing])
    # A root never examined is not claimed present, yet is still reported as not read.
    assert unchecked.exists is False
    assert importer._music_roots_not_read() == [waiting.path, unchecked.path]


def test_an_empty_but_readable_folder_imports_zero_without_complaint(tmp_path: Path, data_dir: Path) -> None:
    """The one case where "0 tracks" is a true statement."""
    empty = tmp_path / "empty"
    empty.mkdir()
    _sink, emit = _emit_sink()
    outcome = importer.run_folder_import(data_dir, emit=emit, roots=[empty])
    assert outcome.files_seen == 0
    assert outcome.tracks_written == 0
    assert outcome.unreadable_roots == []
