"""[if] a local waveform cache entry is stale, crashed, or admission is full [then] it revalidates or answers not_decoded, [else stop]."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from apps.analysis_waveform import local_waveform
from tests import fs_clock
from tests.webui.local_waveform_decode_support import (  # noqa: F401
    LOCAL_SID,
    _insert_local_track,
    _write_wav,
    audio_file,
    broken_audio_file,
    client,
)

pytestmark = [pytest.mark.requirement("PARITY-03"), pytest.mark.rb_parity]


def _peaks(columns: int) -> np.ndarray:
    """``(columns, 3)`` tri-band peaks, each band a different constant."""
    return np.stack(
        [
            np.arange(columns, dtype=np.uint8),
            np.full(columns, 9, dtype=np.uint8),
            np.full(columns, 240, dtype=np.uint8),
        ],
        axis=1,
    )


def test_cache_entry_is_revalidated_against_its_source_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "cache")
    source = tmp_path / "source.wav"
    _write_wav(source, loud_s=1.0, silent_s=0.0)
    peaks = _peaks(600)

    key = local_waveform._decode_key(source)
    local_waveform._store_peaks(LOCAL_SID, key, peaks)
    assert np.array_equal(local_waveform._cached_peaks(LOCAL_SID, key), peaks)
    assert local_waveform.local_preview_strip(LOCAL_SID)[0] is not None

    _write_wav(source, loud_s=2.0, silent_s=0.0)
    moved = local_waveform._decode_key(source)
    assert local_waveform._cached_peaks(LOCAL_SID, moved) is None
    assert local_waveform.local_preview_strip(LOCAL_SID) == (None, None), (
        "a strip must not outlive the bytes it was decoded from"
    )


def _seed_cached_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, os.stat_result]:
    """A source.wav with one cached peaks entry, ready for a replacement scenario."""
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "cache")
    source = tmp_path / "source.wav"
    _write_wav(source, loud_s=1.0, silent_s=0.0)
    key = local_waveform._decode_key(source)
    local_waveform._store_peaks(LOCAL_SID, key, _peaks(600))
    assert local_waveform._cached_peaks(LOCAL_SID, key) is not None
    return source, source.stat()


def test_a_same_mtime_same_size_replacement_is_still_detected_via_inode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rename-based replace (routes/relocate.py's own pattern) can preserve mtime
    and size - inode still moves (discussion_r3907973976; same fix as
    apps/vocals/cache.py, Sat 8 Aug 2026)."""
    source, original_stat = _seed_cached_source(tmp_path, monkeypatch)
    replacement = tmp_path / "source.wav.tmp"
    _write_wav(replacement, loud_s=1.0, silent_s=0.0)
    os.utime(replacement, (original_stat.st_atime, original_stat.st_mtime))
    os.replace(replacement, source)
    new_stat = source.stat()
    assert new_stat.st_mtime == original_stat.st_mtime
    assert new_stat.st_size == original_stat.st_size
    assert new_stat.st_ino != original_stat.st_ino, "must land on a new inode to test the fix"
    assert local_waveform._cached_peaks(LOCAL_SID, local_waveform._decode_key(source)) is None


@pytest.mark.skipif(os.name != "posix", reason="ctime is POSIX-only; see _source_key")
def test_an_in_place_overwrite_with_restored_mtime_is_still_detected_via_ctime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same inode, mtime restored via os.utime - ctime still moves (discussion_r3908286640)."""
    source, original_stat = _seed_cached_source(tmp_path, monkeypatch)
    with open(source, "r+b") as fh:
        fh.write(b"\x00")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    # The ctime this test is ABOUT has to have actually moved. Inode times come
    # from the kernel's coarse clock, so on a fast machine the seed, the
    # overwrite and the restore can all land inside one timer tick and leave
    # ctime numerically unchanged - the cache then hits for a reason that has
    # nothing to do with the code under test. Re-asserting the SAME restored
    # mtime keeps the precondition below exact while ctime advances.
    new_stat = fs_clock.stamp_until(
        source,
        lambda stat: stat.st_ctime_ns != original_stat.st_ctime_ns,
        "ctime moved while the restored mtime stayed put",
        times_ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
    )
    assert new_stat.st_mtime_ns == original_stat.st_mtime_ns
    assert new_stat.st_size == original_stat.st_size
    assert new_stat.st_ino == original_stat.st_ino, "same inode: testing the in-place gap"
    assert local_waveform._cached_peaks(LOCAL_SID, local_waveform._decode_key(source)) is None


def test_an_in_place_overwrite_with_restored_mtime_misses_via_content_fp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same inode, size, and restored mtime - content_fp still moves (issue #6500)."""
    source, original_stat = _seed_cached_source(tmp_path, monkeypatch)
    with open(source, "r+b") as fh:
        fh.write(b"\x00")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    new_stat = source.stat()
    assert new_stat.st_mtime_ns == original_stat.st_mtime_ns
    assert new_stat.st_size == original_stat.st_size
    assert new_stat.st_ino == original_stat.st_ino, "same inode: testing the in-place gap"
    assert local_waveform._cached_peaks(LOCAL_SID, local_waveform._decode_key(source)) is None


def test_a_crash_mid_publish_leaves_the_cache_recoverable_not_half_broken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_store_peaks writes two files; if the process dies between them, the
    ENTRY file (what _cached_peaks gates on) must be the one still missing, or a
    crash leaves the entry present and the strip sidecar permanently absent."""
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "cache")
    source = tmp_path / "source.wav"
    _write_wav(source, loud_s=1.0, silent_s=0.0)
    key = local_waveform._decode_key(source)
    peaks = _peaks(600)

    real_write_json = local_waveform._write_json
    calls = 0

    def _write_json_dies_on_second_call(path: Path, entry: dict) -> None:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated crash mid-publish")
        real_write_json(path, entry)

    monkeypatch.setattr(local_waveform, "_write_json", _write_json_dies_on_second_call)
    with pytest.raises(OSError, match="simulated crash mid-publish"):
        local_waveform._store_peaks(LOCAL_SID, key, peaks)

    assert local_waveform._strip_path(LOCAL_SID).exists(), "the strip must be written first so a crash cannot lose it"
    assert not local_waveform._entry_path(LOCAL_SID).exists(), "the entry must be the one still missing after a crash"
    assert local_waveform._cached_peaks(LOCAL_SID, key) is None, (
        "a missing entry must read as a cache MISS so the next request "
        "recomputes and republishes both files, instead of the half-"
        "published pair reading as done forever"
    )


# ----- decode admission (thread-pool protection) -------------------------------


def test_admission_cap_answers_not_decoded_instead_of_parking_a_thread(
    tmp_path: Path, audio_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Saturating the real admission semaphore (not a mock) must turn away the
    next caller immediately, not park it behind ffmpeg or the queue-wait timeout."""
    state_path = tmp_path / "state.db"
    _insert_local_track(state_path, LOCAL_SID, str(audio_file))
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "cache")
    holders = [
        local_waveform._DECODE_ADMISSION.acquire(blocking=False) for _ in range(local_waveform.MAX_DECODE_WAITERS)
    ]
    assert all(holders), "test setup must actually saturate the real admission gate"
    try:
        with pytest.raises(local_waveform.LocalDecodeUnavailable, match="already in flight"):
            local_waveform.ensure_local_peaks(LOCAL_SID)
    finally:
        for _ in holders:
            local_waveform._DECODE_ADMISSION.release()


def test_queue_wait_timeout_answers_not_decoded_instead_of_hanging(
    tmp_path: Path, audio_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With both real decode slots genuinely held, a request must give up after
    DECODE_QUEUE_WAIT_S, not hang for the full 180s ffmpeg timeout."""
    state_path = tmp_path / "state.db"
    _insert_local_track(state_path, LOCAL_SID, str(audio_file))
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    monkeypatch.setattr(rb_config, "LOCAL_WAVEFORM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(local_waveform, "DECODE_QUEUE_WAIT_S", 0.2)
    held = [local_waveform._DECODE_SLOTS.acquire(blocking=False) for _ in range(local_waveform.MAX_CONCURRENT_DECODES)]
    assert all(held), "test setup must actually hold both real decode slots"
    try:
        with pytest.raises(local_waveform.LocalDecodeUnavailable, match="no decode slot"):
            local_waveform.ensure_local_peaks(LOCAL_SID)
    finally:
        for _ in held:
            local_waveform._DECODE_SLOTS.release()


# ----- retryable vs permanent not_decoded ---------------------------------------


def test_saturated_admission_answers_retryable_and_is_never_cached(
    client: TestClient,
) -> None:
    """A transient decoder-saturation reject is per-request, not per-track: the
    payload says retryable: true and the route sends Cache-Control: no-store."""
    holders = [
        local_waveform._DECODE_ADMISSION.acquire(blocking=False) for _ in range(local_waveform.MAX_DECODE_WAITERS)
    ]
    assert all(holders), "test setup must actually saturate the real admission gate"
    try:
        response = client.get(f"/api/v1/tracks/{LOCAL_SID}/anlz")
    finally:
        for _ in holders:
            local_waveform._DECODE_ADMISSION.release()
    assert response.status_code == 200, response.text
    local = response.json()["local_waveform"]
    assert local["status"] == "not_decoded"
    assert local["retryable"] is True
    assert response.headers["cache-control"] == "no-store"


def test_missing_ffmpeg_not_decoded_is_not_retryable_and_stays_revalidatable(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A track this host genuinely cannot decode is a fact about the track, not
    a queue hiccup: no retryable claim, and the response is still held (not
    dropped outright like the saturated-admission case above), just revalidated
    rather than replayed blind. `public, max-age=3600` predates c7004cdc0/
    1e5fdf2d0, which made every non-retryable /anlz response `private, no-cache`
    plus an ETag: this endpoint's beatgrid can change under a local track too
    (the own-beatgrid overlay applies on this same branch), so nothing about the
    LOCAL_SID fixture makes it exempt from the promotion-safety fix those
    commits describe (Codex P1 BLOCKING, PR #1587)."""
    monkeypatch.setenv("MDT_WAVEFORM_DECODER", "ffmpeg")  # no engine fallback
    monkeypatch.setenv("PATH", str(tmp_path / "no-binaries-here"))
    response = client.get(f"/api/v1/tracks/{LOCAL_SID}/anlz")
    assert response.status_code == 200, response.text
    local = response.json()["local_waveform"]
    assert local["status"] == "not_decoded"
    assert local.get("retryable") is not True
    # Storable-and-revalidated, not `no-store`: that is what separates this
    # permanent fact from the transient retryable case above. PARITY-02 made the
    # body depend on a process-local toggle that does not appear in the URL, so
    # the freshness rule is `no-cache` plus an ETag rather than a 1h max-age
    # (discussion_r3970967302); the distinction this test exists for is intact.
    assert response.headers["cache-control"] == "private, no-cache"
    assert response.headers["etag"]


@pytest.mark.requires_ffmpeg
def test_successful_decode_stays_revalidatable(client: TestClient) -> None:
    response = client.get(f"/api/v1/tracks/{LOCAL_SID}/anlz")
    assert response.status_code == 200, response.text
    assert response.json()["local_waveform"]["status"] == "decoded"
    assert response.headers["cache-control"] == "private, no-cache"
    etag = response.headers["etag"]
    assert etag

    # The bytes still stay off the wire when nothing changed, which is the half
    # of "cacheable" this test was written to protect.
    revalidated = client.get(f"/api/v1/tracks/{LOCAL_SID}/anlz", headers={"If-None-Match": etag})
    assert revalidated.status_code == 304
    assert revalidated.content == b""
