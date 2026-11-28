"""Tests for :mod:`apps.sets.recording_track`, the finished recording's library fields."""

from __future__ import annotations

import wave
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from apps.sets.recording_track import recording_track_fields

STARTED = datetime(2026, 11, 14, 22, 5, tzinfo=UTC)
LONDON = ZoneInfo("Europe/London")


def _wav(path: Path, seconds: float, rate: int = 8000) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


def _loaded(timestamp_s: float, stable_id: str, title: str, artist: str) -> dict:
    return {
        "action": "track_loaded",
        "timestamp_s": timestamp_s,
        "track_stable_id": stable_id,
        "deck": "A",
        "value": {"title": title, "artist": artist},
    }


TIMELINE = [
    _loaded(0.0, "t1", "Opener", "Artist One"),
    {"action": "play", "timestamp_s": 1.0},
    _loaded(60.0, "t2", "Middle", "Artist Two"),
    _loaded(120.0, "t3", "Closer", "Artist Three"),
]


def test_title_comment_and_duration_from_the_session(tmp_path: Path) -> None:
    """[if] a London session starts 2026-11-14T22:05Z with three track_loaded rows [then] the title, first/last comment and WAV duration follow, [else stop]."""
    track = recording_track_fields(
        started_at_utc=STARTED,
        local_tz=LONDON,
        timeline_events=TIMELINE,
        wav_path=_wav(tmp_path / "s.wav", 2.5),
        dj_name="DJ Test",
    )
    assert track.title == "Set 2026-11-14 22:05"
    assert "Opener" in track.comment and "Closer" in track.comment
    assert "Middle" not in track.comment
    assert abs(track.duration_ms - 2500) <= 1000
    assert track.artists == ("DJ Test",)


@pytest.mark.parametrize("dj_name", ["", "   ", None])
def test_no_dj_name_is_open_dj(tmp_path: Path, dj_name: str | None) -> None:
    """[if] dj_name is empty or None [then] artists is ("Open DJ",), [else stop]."""
    track = recording_track_fields(
        started_at_utc=STARTED,
        local_tz=LONDON,
        timeline_events=TIMELINE,
        wav_path=_wav(tmp_path / "s.wav", 0.5),
        dj_name=dj_name,
    )
    assert track.artists == ("Open DJ",)


def test_no_track_loaded_rows_is_an_empty_comment(tmp_path: Path) -> None:
    """[if] the timeline has no track_loaded rows [then] the comment is empty and nothing raises, [else stop]."""
    track = recording_track_fields(
        started_at_utc=STARTED,
        local_tz=LONDON,
        timeline_events=[{"action": "play", "timestamp_s": 1.0}],
        wav_path=_wav(tmp_path / "s.wav", 0.5),
        dj_name="DJ Test",
    )
    assert track.comment == ""
