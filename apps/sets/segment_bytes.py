"""Count recorded segments that exceed the prescribed audio size thresholds."""

from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG


@dataclass(frozen=True)
class AudioBytes:
    """Counts of qualifying files, not byte totals or proof of decodable audio."""

    wav_files: int
    mp3_files: int

    @property
    def has_audio(self) -> bool:
        """Whether either format has at least one qualifying segment."""
        return self.wav_files > 0 or self.mp3_files > 0


def audio_bytes_written(session_dir: Path) -> AudioBytes:
    """Count direct-child audio_*.wav over 44 bytes and audio_*.mp3 over 0.

    A missing directory has no audio. Other filesystem errors propagate.
    This read-only size heuristic does not decode or inspect audio contents.
    """
    try:
        segments = list(session_dir.iterdir())
    except FileNotFoundError:
        return AudioBytes(wav_files=0, mp3_files=0)

    wav_files = 0
    mp3_files = 0
    for segment in segments:
        if not segment.name.startswith("audio_") or segment.suffix not in (".wav", ".mp3"):
            continue
        metadata = segment.stat()
        if not S_ISREG(metadata.st_mode):
            continue
        if segment.suffix == ".wav" and metadata.st_size > 44:
            wav_files += 1
        elif segment.suffix == ".mp3" and metadata.st_size > 0:
            mp3_files += 1

    return AudioBytes(wav_files=wav_files, mp3_files=mp3_files)
