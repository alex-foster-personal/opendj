"""LYRICS-NOASR: no CloudSync hub on this install is a lyrics answer, not a failure.

[if] LRCLIB misses and ASR has no transport [then] a no_source verdict, never a raise
[if] that verdict exists and the install is still unconfigured [then] it is final
[if] CloudSync becomes configured [then] the verdict is no longer final (ASR is asked again)
[if] the freshness check gets no data_dir [then] the verdict is not final
[if] the hub is configured but unreachable [then] the fetch still raises (retryable)
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from apps.cloud import stem_index
from apps.cloud.lyrics_asr_source import LYRICS_ASR_HUB_UNREACHABLE, LYRICS_ASR_NOT_CONFIGURED
from apps.lyrics import fetch_verdicts
from apps.lyrics.asr_source import AsrLyricsProvider, LyricsAsrFetchError
from apps.lyrics.asr_transport_state import asr_transport_configured
from apps.lyrics.fetch_verdicts import is_terminal_fresh, load_verdict
from apps.lyrics.service import LyricsFetchService, Track

VOCALS = "c" * 64


class _NoLrclib:
    def fetch_synced(self, track: Track) -> str | None:
        return None


class _NoTransport:
    def build(self, data_dir: Path) -> None:
        return None


class _RaisingAsr:
    def fetch_transcript(self, stable_id: str) -> object:
        raise LyricsAsrFetchError(LYRICS_ASR_HUB_UNREACHABLE, "hub down")


def _seed(tmp_path: Path, stable_id: str) -> None:
    state = tmp_path / "state"
    state.mkdir()
    conn = sqlite3.connect(state / "state.db")
    conn.execute(
        "CREATE TABLE tracks (stable_id TEXT PRIMARY KEY, title TEXT, artists_json TEXT, "
        "duration_ms INTEGER, deleted_at TEXT)"
    )
    conn.execute("INSERT INTO tracks VALUES (?, 'Title', '[\"Artist\"]', 180000, NULL)", (stable_id,))
    conn.commit()
    conn.close()
    stem_index.save_cached_index(tmp_path, {stable_id: {"manifest.json": "b" * 64, "vocals.wav": VOCALS}})


def _no_asr_service(tmp_path: Path) -> LyricsFetchService:
    return LyricsFetchService(
        tmp_path,
        provider=_NoLrclib(),
        asr_provider=AsrLyricsProvider(tmp_path, transport_factory=_NoTransport(), machine_id="m"),
    )


def test_no_transport_records_no_source_instead_of_failing(tmp_path: Path) -> None:
    _seed(tmp_path, "inst")
    result = _no_asr_service(tmp_path).fetch_or_resolve(Track("inst", "Artist", "Title", 180))
    assert result.outcome == "no_source"
    verdict = load_verdict(tmp_path, "inst")
    assert verdict is not None and verdict.outcome == "no_source"
    assert verdict.hub_code == LYRICS_ASR_NOT_CONFIGURED and verdict.vocals_sha256 == VOCALS


def test_verdict_is_final_only_while_unconfigured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed(tmp_path, "inst")
    _no_asr_service(tmp_path).fetch_or_resolve(Track("inst", "Artist", "Title", 180))
    verdict = load_verdict(tmp_path, "inst")
    assert verdict is not None
    monkeypatch.setattr(fetch_verdicts, "asr_transport_configured", lambda _d: False)
    assert is_terminal_fresh(verdict, VOCALS, data_dir=tmp_path)
    assert not is_terminal_fresh(verdict, VOCALS), "no data_dir: cannot prove the install is unconfigured"
    assert not is_terminal_fresh(verdict, "d" * 64, data_dir=tmp_path), "new vocals stem: ask again"
    monkeypatch.setattr(fetch_verdicts, "asr_transport_configured", lambda _d: True)
    assert not is_terminal_fresh(verdict, VOCALS, data_dir=tmp_path), "CloudSync now configured: ask ASR"


def test_unconfigured_install_reads_as_unconfigured(tmp_path: Path) -> None:
    assert asr_transport_configured(tmp_path) is False


def test_unreachable_hub_still_raises(tmp_path: Path) -> None:
    _seed(tmp_path, "voc")
    service = LyricsFetchService(tmp_path, provider=_NoLrclib(), asr_provider=_RaisingAsr())
    with pytest.raises(LyricsAsrFetchError):
        service.fetch_or_resolve(Track("voc", "Artist", "Title", 180))
    assert load_verdict(tmp_path, "voc") is None
