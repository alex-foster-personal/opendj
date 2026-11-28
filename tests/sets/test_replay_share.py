"""SETREC-16796: hosted replay bundle of a recorded pairing or set.

Regression lines:
  - if session_pairings does not give one pairing per consecutive play then broken
  - if fold_controls leaks a pre-window event into the window, or drops the state it set, then broken
  - if build_replay_bundle puts a control event on the set clock instead of the mix clock then broken
  - if a hidden track's title reaches replay.json then broken
  - if publish_bundle accepts a short or non [a-z0-9] token then broken
  - if POST replay-share runs for a remote client or without the audio acknowledgement then broken
"""

from __future__ import annotations

import json
import math
import wave
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.sets import paths as sets_paths_mod
from apps.sets.control_events import ControlEventV2
from apps.sets.replay_share import (
    CFG,
    PairingNotFound,
    ReplayShareError,
    build_replay_bundle,
    fold_controls,
    publish_bundle,
    session_pairings,
    stage_site,
    three_band_waveform,
)
from apps.sets.state import Event, SetsState
from apps.shared.ffmpeg import FfmpegUnavailable, resolve_ffmpeg_including_homebrew
from tests.sets.conftest import hide_track_in_state_db, mount_sets_router

REQ = "SETREC-16796"
SID = "2026-11-18T16-54-04"
STARTED = "2026-11-18T16:54:04.000+00:00"
RATE = 48000


def _write_sine_wav(path: Path, seconds: float) -> None:
    frames = int(seconds * RATE)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        tone = (np.sin(2 * math.pi * 220 * np.arange(frames) / RATE) * 8000).astype("<i2")
        wf.writeframes(np.repeat(tone, 2).tobytes())


def _play(t: float, deck: str, stable_id: str, title: str, audible_s: float) -> Event:
    return Event(
        session_id=SID,
        timestamp_s=t,
        wall_clock=STARTED,
        action="track_loaded",
        source="opendj_decks",
        deck=deck,
        track_stable_id=stable_id,
        value={
            "title": title,
            "artist": "Artist",
            "duration_ms": 200_000.0,
            "position_ms": audible_s * 1000.0,
            "audible_s": audible_s,
        },
    )


def _control(seq: int, at_s: float, control: str, value: object, deck: int | None) -> ControlEventV2:
    return ControlEventV2(
        session_id=SID,
        seq=seq,
        sample=round(at_s * RATE),
        sample_rate=RATE,
        wall_clock="2026-11-18T16:54:10.000Z",
        control=control,
        value=value,
        kind="set",
        source="user",
        deck=deck,
    )


@pytest.fixture
def seeded_root(sets_root: Path) -> Path:
    """Three plays (two pairings), a 40 s wav segment starting 1 s into the set, and mixer moves."""
    session = sets_root / SID
    session.mkdir()
    _write_sine_wav(session / "audio_2026-11-18T16-54-05.wav", 40.0)
    state = SetsState(db_path=sets_root / "sets.db")
    state.open_session(SID, capture_device="Open DJ master mix (internal)", started_at=STARTED)
    state.record_event(_play(1.0, "1", "aaa", "Out Track", 20.0))
    state.record_event(_play(15.0, "2", "bbb", "In Track", 20.0))
    state.record_event(_play(33.0, "1", "ccc", "Third Track", 7.0))
    state.record_control_event(_control(0, 2.0, "mixer.crossfader", 0.0, None))
    state.record_control_event(_control(1, 10.0, "mixer.crossfader", 0.5, None))
    state.record_control_event(_control(2, 12.0, "deck.1.eq.low", 0.2, 1))
    return sets_root


@pytest.mark.requirement(REQ)
def test_pairings_one_per_consecutive_play(seeded_root: Path) -> None:
    """[if] a set has three plays [then] it has two pairings with a clamped lead-in, [else stop]."""
    pairings = session_pairings(SID, sets_root=seeded_root)
    assert [(p.out_play.title, p.in_play.title) for p in pairings] == [
        ("Out Track", "In Track"),
        ("In Track", "Third Track"),
    ]
    first = pairings[0]
    assert first.window_start_s == 0.0  # 15 - 30 s lead-in clamps at the set start
    assert first.window_end_s == pytest.approx(21.0 + CFG.TAIL_S)


@pytest.mark.requirement(REQ)
def test_fold_controls_splits_state_and_window() -> None:
    """[if] set events precede the window [then] they fold into initial and later ones stay out, [else stop]."""
    rows = [
        {"audio_t": 1.0, "control": "mixer.crossfader", "value": 0.1, "kind": "set", "deck": None},
        {"audio_t": 2.0, "control": "deck.1.hot_cue.A", "value": 1, "kind": "trigger", "deck": 1},
        {"audio_t": 5.0, "control": "mixer.crossfader", "value": 0.9, "kind": "set", "deck": None},
        {"audio_t": 50.0, "control": "mixer.crossfader", "value": 0.4, "kind": "set", "deck": None},
    ]
    initial, events = fold_controls(rows, 3.0, 10.0)
    assert initial == {"mixer.crossfader": 0.1}
    assert events == [{"t": 2.0, "control": "mixer.crossfader", "value": 0.9, "kind": "set", "deck": None}]


@pytest.mark.requirement(REQ)
def test_three_band_waveform_is_bytes_per_hop() -> None:
    """[if] a 100 Hz tone is analysed [then] the low band peaks and the high band stays quiet, [else stop]."""
    rate = 11025
    samples = np.sin(2 * math.pi * 100 * np.arange(rate) / rate).astype("<f4")
    wf = three_band_waveform(samples, rate, 0.02)
    assert len(wf["low"]) == len(wf["mid"]) == len(wf["high"]) == 50
    assert max(wf["low"]) == 255 and max(wf["high"]) < 60


def _ffmpeg_or_skip() -> None:
    try:
        resolve_ffmpeg_including_homebrew()
    except FfmpegUnavailable as exc:
        pytest.skip(f"needs ffmpeg: {exc}")


@pytest.mark.requirement(REQ)
def test_bundle_puts_controls_on_the_mix_clock(seeded_root: Path, tmp_path: Path) -> None:
    """[if] a window starts 6 s into the set [then] control events land on the mix clock, [else stop]."""
    _ffmpeg_or_skip()
    out = tmp_path / "bundle"
    bundle = build_replay_bundle(SID, out, start_s=6.0, end_s=26.0, sets_root=seeded_root)
    doc = json.loads((out / "replay.json").read_text(encoding="utf-8"))
    # Audio starts 1 s into the set, so set 6 s is audio 5 s; control audio 10 s is mix 5 s.
    assert doc["audio"]["set_offset_s"] == pytest.approx(6.0)
    assert bundle.duration_s == pytest.approx(20.0, abs=0.1)
    assert doc["initial"] == {"mixer.crossfader": 0.0}
    assert [(e["t"], e["control"]) for e in doc["controls"]] == [(5.0, "mixer.crossfader"), (7.0, "deck.1.eq.low")]
    assert {p["title"] for p in doc["plays"]} == {"Out Track", "In Track"}
    assert (out / "mix.m4a").stat().st_size > 1000


@pytest.mark.requirement(REQ)
def test_bundle_redacts_hidden_tracks(seeded_root: Path, tmp_path: Path) -> None:
    """[if] a track is hidden [then] neither its title nor its stable id reaches replay.json, [else stop]."""
    _ffmpeg_or_skip()
    out = tmp_path / "bundle"
    build_replay_bundle(SID, out, pairing_index=0, sets_root=seeded_root, hidden=frozenset({"aaa"}))
    text = (out / "replay.json").read_text(encoding="utf-8")
    assert "Out Track" not in text and "aaa" not in text


@pytest.mark.requirement(REQ)
def test_pairing_index_out_of_range_fails(seeded_root: Path, tmp_path: Path) -> None:
    """[if] the pairing index is out of range [then] the export raises PairingNotFound, [else stop]."""
    with pytest.raises(PairingNotFound):
        build_replay_bundle(SID, tmp_path / "b", pairing_index=9, sets_root=seeded_root)


@pytest.mark.requirement(REQ)
@pytest.mark.parametrize("token", ["short", "UPPERCASEUPPERCASEUPPERCASE", "has-dash-has-dash-has-dash-x"])
def test_publish_refuses_weak_tokens(tmp_path: Path, token: str) -> None:
    """[if] the share token is short or not [a-z0-9] [then] publish refuses before deploying, [else stop]."""
    with pytest.raises(ReplayShareError, match="share token"):
        publish_bundle(tmp_path, token=token)


@pytest.mark.requirement(REQ)
def test_stage_site_names_the_missing_player_build(tmp_path: Path) -> None:
    """[if] the replay player build is missing [then] the error names the build command, [else stop]."""
    with pytest.raises(ReplayShareError, match="pnpm build:replay"):
        stage_site(tmp_path, tmp_path / "no-build", tmp_path / "site")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


@pytest.fixture
def client(seeded_root: Path, sets_state_db: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(sets_paths_mod, "SETS_DIR", seeded_root)
    app = FastAPI()
    app.state.state_db_path = str(sets_state_db)
    app.state.sets_root = seeded_root
    mount_sets_router(app)
    with TestClient(app) as test_client:
        yield test_client


@pytest.mark.requirement(REQ)
def test_pairings_route_lists_a_set_without_manifest(client: TestClient, sets_state_db: Path) -> None:
    """[if] a set has no manifest yet [then] the pairings route still lists it with hidden titles redacted, [else stop]."""
    hide_track_in_state_db(sets_state_db, "bbb")
    rows = client.get(f"/api/sets/{SID}/pairings").json()
    assert [r["index"] for r in rows] == [0, 1]
    assert "In Track" not in rows[0]["label"]
    assert (rows[0]["out_deck"], rows[0]["in_deck"]) == (1, 2)


@pytest.mark.requirement(REQ)
def test_replay_share_requires_the_audio_acknowledgement(client: TestClient) -> None:
    """[if] the audio acknowledgement is missing [then] the route answers 422, [else stop]."""
    res = client.post(f"/api/sets/{SID}/replay-share", json={"pairing_index": 0})
    assert res.status_code == 422


@pytest.mark.requirement(REQ)
def test_replay_share_refuses_remote_clients(seeded_root: Path, sets_state_db: Path) -> None:
    """[if] a remote client asks to publish [then] the route answers 403, [else stop]."""
    app = FastAPI()
    app.state.state_db_path = str(sets_state_db)
    app.state.sets_root = seeded_root
    mount_sets_router(app)
    with TestClient(app, client=("203.0.113.9", 5000)) as remote:
        res = remote.post(f"/api/sets/{SID}/replay-share", json={"confirm_contains_audio": True, "pairing_index": 0})
    assert res.status_code == 403
