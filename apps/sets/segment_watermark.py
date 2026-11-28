"""Stamp recorded WAV and MP3 segments once during explicit finalization."""

from __future__ import annotations

from pathlib import Path

from . import watermark, watermark_wav


def stamp_session_segments(session_dir: Path) -> list[Path]:
    """Apply the privacy note and return only paths newly stamped by this call.

    Existing marks make sequential retries safe, including after a partial pass.
    Format and filesystem errors propagate to the caller.
    """
    segments = sorted(
        [*session_dir.glob("audio_*.wav"), *session_dir.glob("audio_*.mp3")],
        key=lambda path: path.name,
    )
    stamped: list[Path] = []
    for path in segments:
        if not path.is_file():
            continue
        if path.suffix == ".wav":
            if watermark_wav.read_wav_comment(path) == watermark.PRIVACY_NOTE_DEFAULT:
                continue
            watermark_wav.stamp_wav(path)
        elif path.suffix == ".mp3":
            if any(text == watermark.PRIVACY_NOTE_DEFAULT for _, _, text in watermark.read_comm_frames(path)):
                continue
            watermark.stamp(path)
        stamped.append(path)
    return stamped
