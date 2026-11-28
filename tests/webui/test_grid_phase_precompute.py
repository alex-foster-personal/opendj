"""GRID-PHASE-9154: idle warming covers OLTF and yields to deck activity.

[if] an idle pass reaches a Viva or OLTF member [then] its phase is cached, [else stop].
"""

from __future__ import annotations

import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from apps.analysis_beatgrid.phase_refine import SAMPLE_RATE
from apps.shared.state import db as state_db
from apps.webui.server.coverage_drain_analysis import DeckGate, LOAD_SETTLE_S
from apps.webui.server.rb_vendor_pkg import grid_phase_overlay

pytestmark = pytest.mark.requirement("GRID-PHASE-9154")

SID = "sid-oltf"


def _seed_playlist(
    db_path: Path,
    stable_ids: list[str],
    *,
    playlist_id: str = "oltf",
    playlist_name: str = "OLTF - live",
) -> None:
    conn = state_db.open_rw(db_path)
    try:
        now = "2026-11-06T00:00:00Z"
        for stable_id in stable_ids:
            conn.execute(
                "INSERT INTO tracks(stable_id, stable_id_tier, created_at, updated_at) VALUES (?, 'inferred', ?, ?)",
                (stable_id, now, now),
            )
        conn.execute(
            "INSERT INTO playlists(playlist_id, name, vendor, vendor_pl_id, created_at, updated_at) "
            "VALUES (?, ?, 'local', ?, ?, ?)",
            (playlist_id, playlist_name, playlist_id, now, now),
        )
        for position, stable_id in enumerate(stable_ids):
            conn.execute(
                "INSERT INTO playlist_memberships(playlist_id, stable_id, position) VALUES (?, ?, ?)",
                (playlist_id, stable_id, position),
            )
    finally:
        conn.close()


def _kick_wav(path: Path) -> list[float]:
    bpm = 128.0
    kicks = list(np.arange(0.5, 19.5, 60 / bpm))
    samples = np.zeros(round(20 * SAMPLE_RATE), dtype=np.float32)
    pulse_len = round(0.035 * SAMPLE_RATE)
    pulse_t = np.arange(pulse_len) / SAMPLE_RATE
    pulse = (0.8 * np.sin(2 * np.pi * 3000 * pulse_t) * np.exp(-pulse_t * 90)).astype(np.float32)
    for kick in kicks:
        start = round(kick * SAMPLE_RATE)
        samples[start : start + pulse_len] += pulse
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes((np.clip(samples, -1, 1) * 32000).astype("<i2").tobytes())
    return kicks


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg to decode")
def test_oltf_idle_pass_warms_cache_and_next_apply_does_not_decode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "state.db"
    audio_path = tmp_path / "oltf.wav"
    kicks = _kick_wav(audio_path)
    beats = [{"n": index % 4 + 1, "bpm": 128.0, "t": round(kick - 0.012, 5)} for index, kick in enumerate(kicks)]
    _seed_playlist(db_path, [SID])
    block = {"source": "own", "status": "ok", "bpm": 128.0, "bpm_confidence": 0.9, "beats": beats}
    monkeypatch.setenv("MDT_FFMPEG", shutil.which("ffmpeg") or "")
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: audio_path)

    result = grid_phase_overlay.idle_pass(
        conn_factory=lambda: state_db.open_ro(db_path),
        state_db_path=db_path,
        playing_fn=lambda: False,
        payload_fn=lambda _conn, _sid: {"beatgrid": block, "tempo_changes": []},
    )
    assert result.processed == (SID,)
    assert (db_path.parent / grid_phase_overlay.CACHE_FILENAME).is_file()

    def no_decode(*_args: object) -> None:
        raise AssertionError("an OLTF grid warmed during idle must not decode again")

    monkeypatch.setattr(grid_phase_overlay, "decode_mono", no_decode)
    served = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []},
        SID,
        share=False,
        user_edit_stored=False,
        state_db_path=db_path,
    )
    assert served["grid_phase"] == "kick"


def test_idle_pass_yields_before_the_next_member_when_a_deck_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "state.db"
    _seed_playlist(db_path, ["first", "second"])
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: None)
    calls = 0

    def deck_gate() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    result = grid_phase_overlay.idle_pass(
        conn_factory=lambda: state_db.open_ro(db_path),
        state_db_path=db_path,
        playing_fn=deck_gate,
        payload_fn=lambda _conn, _sid: {
            "beatgrid": {"source": "own", "beats": [{"n": 1, "bpm": 128.0, "t": 0.5}]},
            "tempo_changes": [],
        },
    )
    assert result.processed == ("first",)
    assert result.yielded is True
    assert result.remaining == ("second",)


def test_idle_pass_visits_viva_and_oltf_but_not_peak_hour(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "state.db"
    _seed_playlist(db_path, ["viva-track"], playlist_id="viva", playlist_name="Viva")
    _seed_playlist(db_path, ["oltf-track"], playlist_id="oltf", playlist_name="OLTF")
    _seed_playlist(db_path, ["peak-track"], playlist_id="peak", playlist_name="Peak Hour")
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: None)
    seen: list[str] = []

    def payload(_conn: object, stable_id: str) -> dict[str, object]:
        seen.append(stable_id)
        return {"beatgrid": {"source": "own", "beats": [{"n": 1, "bpm": 128.0, "t": 0.5}]}, "tempo_changes": []}

    result = grid_phase_overlay.idle_pass(
        conn_factory=lambda: state_db.open_ro(db_path),
        state_db_path=db_path,
        playing_fn=lambda: False,
        payload_fn=payload,
    )
    assert result.processed == ("oltf-track", "viva-track")
    assert seen == ["oltf-track", "viva-track"]


def test_idle_pass_uses_deck_gate_for_new_stopped_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "state.db"
    _seed_playlist(db_path, ["new-track"])
    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: None)
    clock = type("Clock", (), {"now": 1_000.0, "__call__": lambda self: self.now})()
    mirror: dict[str, object] = {"decks": {"1": {"stable_id": "old-track", "playing": False}}}
    gate = DeckGate(lambda: mirror, clock=clock)
    assert gate() is True
    clock.now += LOAD_SETTLE_S + 1
    mirror["decks"] = {"1": {"stable_id": "new-track", "playing": False}}

    def payload(_conn: object, _stable_id: str) -> dict[str, object]:
        return {"beatgrid": {"source": "own", "beats": [{"n": 1, "bpm": 128.0, "t": 0.5}]}, "tempo_changes": []}

    yielded = grid_phase_overlay.idle_pass(
        conn_factory=lambda: state_db.open_ro(db_path),
        state_db_path=db_path,
        playing_fn=gate,
        payload_fn=payload,
    )
    assert yielded.processed == ()
    assert yielded.yielded is True
    assert yielded.remaining == ("new-track",)

    clock.now += LOAD_SETTLE_S + 1
    resumed = grid_phase_overlay.idle_pass(
        conn_factory=lambda: state_db.open_ro(db_path),
        state_db_path=db_path,
        playing_fn=gate,
        payload_fn=payload,
    )
    assert resumed.processed == ("new-track",)
    assert resumed.yielded is False
