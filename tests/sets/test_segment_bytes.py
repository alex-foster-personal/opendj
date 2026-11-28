"""Real filesystem coverage for set segment size thresholds.

[if] eligible segments exist [then] file counts and audio presence match, [else stop].
"""

from pathlib import Path

import pytest

from apps.sets.segment_bytes import AudioBytes, audio_bytes_written

pytestmark = pytest.mark.requirement("SET-01")


def test_missing_directory_has_no_audio_and_stays_missing(tmp_path: Path) -> None:
    session_dir = tmp_path / "missing"

    result = audio_bytes_written(session_dir)

    assert result == AudioBytes(wav_files=0, mp3_files=0)
    assert result.has_audio is False
    assert not session_dir.exists()


@pytest.mark.parametrize(
    ("segments", "wav_files", "mp3_files"),
    [
        ({}, 0, 0),
        ({"audio_000.wav": 0, "audio_001.wav": 43, "audio_002.wav": 44, "audio_001.mp3": 0}, 0, 0),
        ({"audio_000.wav": 45}, 1, 0),
        ({"audio_000.mp3": 1}, 0, 1),
        ({"timeline.jsonl": 100, "manifest.json": 100}, 0, 0),
    ],
)
def test_segment_size_thresholds(tmp_path: Path, segments: dict[str, int], wav_files: int, mp3_files: int) -> None:
    # Synthesized size fixtures, not decoder or playback evidence.
    for name, size in segments.items():
        (tmp_path / name).write_bytes(b"x" * size)

    result = audio_bytes_written(tmp_path)

    assert result == AudioBytes(wav_files=wav_files, mp3_files=mp3_files)
    assert result.has_audio is (wav_files + mp3_files > 0)


def test_mixed_segments_count_files_and_repeated_reads_do_not_mutate(tmp_path: Path) -> None:
    # Different sizes ensure counts cannot be mistaken for byte totals.
    segments = {
        "audio_000.wav": 45,
        "audio_001.wav": 100,
        "audio_002.wav": 44,
        "audio_000.mp3": 1,
        "audio_001.mp3": 2,
        "audio_002.mp3": 300,
        "audio_003.mp3": 0,
        "manifest.json": 100,
    }
    for name, size in segments.items():
        (tmp_path / name).write_bytes(b"x" * size)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}

    first = audio_bytes_written(tmp_path)
    second = audio_bytes_written(tmp_path)

    assert first == second == AudioBytes(wav_files=2, mp3_files=3)
    assert first.has_audio is second.has_audio is True
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_ignores_other_names_formats_directories_and_nested_files(tmp_path: Path) -> None:
    for name in ("other.wav", "other.mp3", "audio_000.flac", "audio_000.aac", "audio_000.WAV", "Audio_000.mp3"):
        (tmp_path / name).write_bytes(b"x" * 100)
    for name in ("audio_dir.wav", "audio_dir.mp3", "nested"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "audio_000.wav").write_bytes(b"x" * 100)
        (directory / "audio_000.mp3").write_bytes(b"x")

    result = audio_bytes_written(tmp_path)

    assert result == AudioBytes(wav_files=0, mp3_files=0)
    assert result.has_audio is False


def test_non_directory_input_fails_explicitly(tmp_path: Path) -> None:
    session_file = tmp_path / "session"
    session_file.write_bytes(b"not a directory")

    with pytest.raises(NotADirectoryError):
        audio_bytes_written(session_file)
