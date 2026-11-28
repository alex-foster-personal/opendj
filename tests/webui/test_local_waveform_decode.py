"""Locally decoded waveform peaks for a track with NO rekordbox mapping.

Cloud-buildable in the same shape as ``test_rb_meta_local_track.py``: a synthetic
state.db in tmp_path holding a track with a real on-disk WAV and no
``track_vendor_ids`` row -- the first-run state, needing no private-path-redacted.

The audio is generated here: two seconds of a loud 60 Hz sine then two seconds of
digital silence, so a payload whose second half is not flat did not come from this
file. 60 Hz sits an octave and a half below the 200 Hz low/mid crossover
(NATIVE-06), so this fixture also says which BAND a value should be in: the low
band carries it and the other two are measured silence.

CI has no ffmpeg on PATH, so tests needing a real decode are marked ``requires_ffmpeg``
and skip there. The peak arithmetic, strip contract and cache revalidation are ALSO
covered directly off raw PCM and peak arrays, so the real-vs-invented check runs
everywhere, not only where a binary happens to exist.

Regression one-liners:
  - if /anlz for an unmapped track serves empty bands while ffmpeg can decode it then broken
  - if the served peaks don't follow the real loud-then-silent audio then broken
  - if the decode isn't cached under private-path-redacted then broken
  - if a cached entry survives its audio file changing then broken
  - if a missing ffmpeg produces a waveform instead of an explicit not_decoded then broken
  - if undecodable audio produces a waveform instead of an explicit not_decoded then broken
  - if a browser row invents preview_b64 before the decode has run then broken
  - if a browser row lacks preview_b64 after the decode has run then broken
  - if an unknown stable_id stops 404ing TRACK_NOT_FOUND then broken
  - if an unset MDT_LIBRARY_MODE off darwin is swallowed into an empty lane then broken
  - if the three served bands are one envelope copied three times then broken
  - if a cache entry outlives a change to the file it was decoded from then broken
  - if the admission cap parks a request thread instead of an immediate not_decoded then broken
  - if a crash between the strip and entry writes leaves the entry but not the strip then broken
  - if a same-mtime, same-size rename to a new inode still reads as cache-current then broken
  - if an in-place rewrite with a restored mtime and same inode reads as cache-current then broken

[if] an unmapped track is decoded locally [then] peaks cache on disk and failures stay
explicit, [else stop].
"""
from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.adapters.rekordbox import config as rb_config
from tests.webui.local_waveform_decode_support import (  # noqa: F401
    BROKEN_SID,
    GONE_SID,
    LOCAL_SID,
    UNKNOWN_SID,
    _anlz,
    _row,
    _write_wav,
    audio_file,
    broken_audio_file,
    client,
)

pytestmark = [pytest.mark.requirement("PARITY-03"), pytest.mark.rb_parity]


# ----- the decode itself ------------------------------------------------------


@pytest.mark.requires_ffmpeg
def test_unmapped_track_serves_locally_decoded_peaks(client: TestClient) -> None:
    payload = _anlz(client, LOCAL_SID)
    local = payload["local_waveform"]
    assert local["status"] == "decoded"
    assert local["reason"] is None
    # The decoded strip rides back on this same response (issue #735) so a
    # browser row that already rendered can adopt it without a reload.
    assert len(base64.b64decode(local["preview_b64"])) == 360
    assert local["preview_max"] > 0
    assert payload["waveform"]["kind"] == "tri"
    detail = payload["waveform"]["detail"]
    assert detail["length"] > 0
    assert len(detail["low"]) == detail["length"]
    # A 60 Hz sine is low-band content. Three MEASURED bands say so; one
    # envelope copied three times could not (NATIVE-06).
    assert max(detail["low"]) > 0.35, (
        "the low band must carry a 60 Hz sine; +6 dBFS headroom maps 0 dBFS below 0.5"
    )
    assert max(detail["mid"]) < 0.1 and max(detail["high"]) < 0.1, (
        "mid and high must be measured silence for a 60 Hz-only file, not a "
        f"copy of the low band; got mid={max(detail['mid'])}, "
        f"high={max(detail['high'])}"
    )
    assert payload["waveform"]["preview"]["length"] > 0


@pytest.mark.requires_ffmpeg
def test_peaks_follow_the_real_audio(client: TestClient) -> None:
    detail = _anlz(client, LOCAL_SID)["waveform"]["detail"]
    values = detail["low"]
    half = len(values) // 2
    loud = values[: half - 2]
    silent = values[half + 2 :]
    assert max(loud) > 0.35, (
        "a full-scale sine must decode well above silence; headroom keeps it below 1.0"
    )
    assert max(silent) == 0.0, "digital silence must decode flat, not synthesised"


@pytest.mark.requires_ffmpeg
def test_decode_is_cached_on_disk_and_reused_without_ffmpeg(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _anlz(client, LOCAL_SID)
    cache_dir = tmp_path / "local-waveform-cache"
    assert (cache_dir / f"{LOCAL_SID}.json").is_file()
    assert (cache_dir / f"{LOCAL_SID}.strip.json").is_file()
    # No decoder at all on the warm read: strip ffmpeg from PATH AND point the
    # engine lookup at a missing binary. Hiding only ffmpeg leaves a checkout
    # odj-audio, and auto then keys the read as "engine", which is a different
    # decode convention than the ffmpeg-written entry and rightly rebuilds it
    # (issue #6281 makes auto pick ffmpeg for WAV beside a repo-debug engine).
    monkeypatch.setenv("PATH", str(tmp_path / "no-binaries-here"))
    monkeypatch.setenv("ODJ_AUDIO_BIN", str(tmp_path / "no-binaries-here" / "odj-audio"))
    second = _anlz(client, LOCAL_SID)
    assert second["waveform"] == first["waveform"], "warm cache must not re-decode"
    assert second["local_waveform"]["status"] == "decoded"


@pytest.mark.requires_ffmpeg
def test_cache_entry_dies_with_its_audio_file(
    client: TestClient, audio_file: Path
) -> None:
    before = _anlz(client, LOCAL_SID)["waveform"]["detail"]["low"]
    assert max(before) > 0.35
    _write_wav(audio_file, loud_s=0.0, silent_s=3.0)
    after = _anlz(client, LOCAL_SID)["waveform"]["detail"]["low"]
    assert max(after) == 0.0, "the re-decode must follow the new bytes"
    assert before != after


# ----- honest failure states --------------------------------------------------


def test_missing_ffmpeg_yields_an_explicit_not_decoded(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Pinned to ffmpeg: under the default ``auto`` a built engine decodes it
    # (the next test), which is the point of having one.
    monkeypatch.setenv("MDT_WAVEFORM_DECODER", "ffmpeg")
    monkeypatch.setenv("PATH", str(tmp_path / "no-binaries-here"))
    payload = _anlz(client, LOCAL_SID)
    assert payload["local_waveform"]["status"] == "not_decoded"
    assert "ffmpeg" in payload["local_waveform"]["reason"]
    assert payload["waveform"]["detail"] == {
        "length": 0, "low": [], "mid": [], "high": []
    }
    assert payload["waveform"]["preview"]["length"] == 0


def test_missing_ffmpeg_still_decodes_through_the_engine(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Own waveforms with nothing installed: ``odj-audio waveform`` alone."""
    from apps.analysis_waveform import decode

    try:
        decode.resolve_engine()
    except decode.LocalDecodeUnavailable as exc:
        pytest.skip(f"no odj-audio build here: {exc.reason}")
    monkeypatch.setenv("PATH", str(tmp_path / "no-binaries-here"))
    # Control first, while nothing is cached: forcing the missing ffmpeg is an
    # honest not_decoded, so the decoded state below comes from the engine.
    monkeypatch.setenv("MDT_WAVEFORM_DECODER", "ffmpeg")
    assert _anlz(client, LOCAL_SID)["local_waveform"]["status"] == "not_decoded"
    monkeypatch.delenv("MDT_WAVEFORM_DECODER")
    payload = _anlz(client, LOCAL_SID)
    assert payload["local_waveform"]["status"] == "decoded", payload["local_waveform"]
    assert payload["waveform"]["kind"] == "tri"
    assert max(payload["waveform"]["detail"]["low"]) > 0.35


@pytest.mark.requires_ffmpeg
def test_undecodable_audio_yields_an_explicit_not_decoded(client: TestClient) -> None:
    payload = _anlz(client, BROKEN_SID)
    assert payload["local_waveform"]["status"] == "not_decoded"
    assert payload["waveform"]["detail"]["length"] == 0


def test_missing_audio_file_yields_an_explicit_not_decoded(client: TestClient) -> None:
    payload = _anlz(client, GONE_SID)
    assert payload["local_waveform"]["status"] == "not_decoded"
    assert payload["waveform"]["detail"]["length"] == 0


@pytest.mark.skipif(
    sys.platform == "darwin", reason="unset MDT_LIBRARY_MODE is local on darwin"
)
def test_unset_library_mode_fails_loudly_rather_than_emptying_the_lane(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audio resolver carries the library-mode contract; a silently
    empty waveform lane would hide a host misconfiguration rather than report it."""
    monkeypatch.delenv("MDT_LIBRARY_MODE", raising=False)
    with pytest.raises(RuntimeError, match="MDT_LIBRARY_MODE"):
        client.get(f"/api/v1/tracks/{LOCAL_SID}/anlz")


def test_unknown_stable_id_still_404s_loudly(client: TestClient) -> None:
    response = client.get(f"/api/v1/tracks/{UNKNOWN_SID}/anlz")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "TRACK_NOT_FOUND"


# ----- the browser preview strip ----------------------------------------------


def test_browser_row_has_no_strip_before_the_decode_runs(
    client: TestClient, audio_file: Path
) -> None:
    row = _row(LOCAL_SID, str(audio_file))
    assert row["preview_b64"] is None
    assert row["preview_max"] is None


@pytest.mark.requires_ffmpeg
def test_browser_row_gains_the_decoded_strip(
    client: TestClient, audio_file: Path
) -> None:
    _anlz(client, LOCAL_SID)
    row = _row(LOCAL_SID, str(audio_file))
    raw = base64.b64decode(row["preview_b64"])
    assert len(raw) == 360, "120 cols x 3 bands, same contract as the ANLZ strip"
    assert row["preview_max"] == max(raw)
    assert max(raw[: 180]) > max(raw[180:]), "loud half then silent half"


@pytest.mark.requires_ffmpeg
@pytest.mark.requirement("NATIVE-21")
def test_a_lost_strip_is_republished_from_cached_peaks(
    client: TestClient, audio_file: Path
) -> None:
    """[if] the strip sidecar is lost but peaks are cached [then] it comes back, [else stop]."""
    from apps.analysis_waveform import local_waveform

    _anlz(client, LOCAL_SID)
    strip = rb_config.LOCAL_WAVEFORM_CACHE_DIR / f"{LOCAL_SID}.strip.json"
    strip.unlink()
    assert _row(LOCAL_SID, str(audio_file))["preview_b64"] is None
    local_waveform.ensure_local_peaks(LOCAL_SID)
    assert _row(LOCAL_SID, str(audio_file))["preview_b64"] is not None
