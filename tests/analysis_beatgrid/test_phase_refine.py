"""GRID-PHASE-01: the own grid slides onto the kick.

Synthetic fixtures place kicks (a 3 kHz-to-50 Hz chirp: click plus body, over
a bass pad and noise) at known times, then hand the refinement a grid offset
by the errors measured on "Viva - The cut" (Wed 4 Nov 2026): +12 ms (Aria),
-13 ms (O Fortuna), +23 ms (Bring it BACH). On the real files, refined grids
landed within 3 ms of Mixed In Key's on all 10 tracks where MIK's own lines
sit on the kick (`.planning/REQUIREMENTS.md` GRID-PHASE-01 carries the table);
`MDT_GRID_PHASE_GROUND_TRUTH=<playlist json>` reruns that check on a library.

-Claude
"""
from __future__ import annotations

import json
import os
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest

from apps.analysis_beatgrid import phase_refine
from apps.analysis_beatgrid.mik_grid import phase_offset_ms, read_mik_beatgrid
from apps.webui.server.rb_vendor_pkg import grid_phase_overlay

SR = phase_refine.SAMPLE_RATE
BPM = 128.0


def _kick_track(seconds: float = 40.0, *, first: float = 0.5, kicks: bool = True) -> tuple[np.ndarray, list[float]]:
    rng = np.random.default_rng(7)
    t = np.arange(int(SR * seconds)) / SR
    x = 0.08 * np.sin(2 * np.pi * 45 * t) + 0.02 * rng.standard_normal(len(t))
    times = list(np.arange(first, seconds - 1, 60 / BPM))
    if kicks:
        n = np.arange(int(0.2 * SR))
        f = 50 + 3000 * np.exp(-n / SR / 0.004)
        kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-n / SR / 0.06)
        for k in times:
            i = round(k * SR)
            x[i : i + len(n)] += kick
    return x.astype(np.float32), times


def _refine(pcm: np.ndarray, grid: list[float]) -> phase_refine.PhaseRefinement:
    env, rate = phase_refine.click_envelope(pcm)
    return phase_refine.refine_phase(env, rate, grid)


def _peak_lag_ms(pcm: np.ndarray, kicks: list[float]) -> float:
    """Where the click envelope peaks after a kick starts: the line convention MIK uses (about 2 ms)."""
    return _refine(pcm, kicks).shift_ms


@pytest.mark.parametrize("error_ms", [12.0, -13.0, 23.0, -4.0])
def test_grid_off_by_a_measured_error_moves_onto_the_kick(error_ms: float) -> None:
    pcm, kicks = _kick_track()
    lag = _peak_lag_ms(pcm, kicks)
    assert 0.0 <= lag <= 4.0, f"if the click peak sits {lag} ms from the attack the detector is broken"
    result = _refine(pcm, [k - error_ms / 1000 for k in kicks])
    assert result.accepted, f"if a clear kick is refused then broken: {result.reason}"
    assert result.shift_ms - lag == pytest.approx(error_ms, abs=1.0), "if the shift misses the kick by more than 1 ms then broken"


def test_grid_already_on_the_kick_is_left_alone() -> None:
    pcm, kicks = _kick_track()
    lag = _peak_lag_ms(pcm, kicks) / 1000
    result = _refine(pcm, [k + lag for k in kicks])
    assert not result.accepted and abs(result.shift_ms) < 1.0, "if an on-kick grid is moved then broken"


def test_kick_beyond_the_limit_is_refused_not_clamped() -> None:
    pcm, kicks = _kick_track()
    result = _refine(pcm, [k - 0.045 for k in kicks])
    assert not result.accepted and "beyond" in result.reason, "if a 45 ms error is served as a 30 ms clamp then broken"


def test_no_kick_means_no_shift() -> None:
    pcm, kicks = _kick_track(kicks=False)
    result = _refine(pcm, kicks)
    assert not result.accepted and "no clear kick" in result.reason, "if noise moves the grid then broken"


def test_too_few_beats_is_refused() -> None:
    pcm, kicks = _kick_track(seconds=8.0)
    assert not _refine(pcm, kicks[:10]).accepted


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg to decode")
def test_overlay_measures_once_then_serves_from_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pcm, kicks = _kick_track()
    path = tmp_path / "track.wav"
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes((np.clip(pcm, -1, 1) * 32000).astype("<i2").tobytes())
    monkeypatch.setenv("MDT_FFMPEG", shutil.which("ffmpeg") or "")
    beats = [{"n": i % 4 + 1, "bpm": BPM, "t": round(k - 0.012, 5)} for i, k in enumerate(kicks)]
    cache = tmp_path / "grid-phase.json"
    first = grid_phase_overlay.kick_refinement(path, beats, cache)
    lag = _peak_lag_ms(pcm, kicks)
    assert first.accepted and first.shift_ms - lag == pytest.approx(12.0, abs=1.5), first
    monkeypatch.setattr(phase_refine, "decode_mono", lambda *_: pytest.fail("a remembered grid must not decode again"))
    monkeypatch.setattr(grid_phase_overlay, "decode_mono", lambda *_: pytest.fail("a remembered grid must not decode again"))
    assert grid_phase_overlay.kick_refinement(path, beats, cache) == first

    monkeypatch.setattr(grid_phase_overlay, "_playable_path", lambda *_: path)
    block = {"source": "own", "status": "ok", "bpm": BPM, "bpm_confidence": 0.9, "beats": beats, "beat_count": len(beats)}
    out = grid_phase_overlay.apply_grid_phase(
        {"beatgrid": block, "tempo_changes": []}, "sid", share=False, user_edit_stored=False, state_db_path=tmp_path / "state.db"
    )
    assert (out["grid_source"], out["grid_phase"]) == ("own", "kick"), out["grid_source_reason"]
    assert out["beatgrid"]["beats"][0]["t"] == pytest.approx(kicks[0] + lag / 1000, abs=0.0015)


GROUND_TRUTH = os.environ.get("MDT_GRID_PHASE_GROUND_TRUTH")


@pytest.mark.skipif(not GROUND_TRUTH, reason="set MDT_GRID_PHASE_GROUND_TRUTH to a dir with viva.json + anlz/<sid>.json")
def test_refined_grid_matches_clean_mik_within_3_ms() -> None:
    root = Path(str(GROUND_TRUTH))
    checked = 0
    for track in json.loads((root / "viva.json").read_text())["tracks"]:
        path = Path(track["file_path"])
        mik = read_mik_beatgrid(path) if path.is_file() else None
        grid = json.loads((root / "anlz" / f"{track['stable_id']}.json").read_text())["beatgrid"]
        if mik is None or not grid.get("beats") or abs(grid["bpm"] - mik.tempo) > 0.05:
            continue
        pcm = phase_refine.decode_mono(path, shutil.which("ffmpeg") or "ffmpeg")
        env, rate = phase_refine.click_envelope(pcm)
        mik_self = phase_refine.refine_phase(env, rate, mik.beats)
        if mik_self.sharpness < phase_refine.MIN_SHARPNESS or abs(mik_self.shift_ms) > 3:
            continue  # MIK's own lines are off the kick here: not ground truth
        ours = [float(b["t"]) for b in grid["beats"]]
        refined = phase_refine.refine_phase(env, rate, ours)
        shift = refined.shift_ms if refined.accepted else 0.0
        residual = phase_offset_ms([t + shift / 1000 for t in ours], mik.beats, mik.tempo)
        assert residual is not None and abs(residual) <= 3.0, f"{track['title']}: {residual} ms from MIK after refinement"
        checked += 1
    assert checked >= 5, f"only {checked} tracks had clean MIK ground truth"


def test_decode_failure_is_loud(tmp_path: Path) -> None:
    bad = tmp_path / "not-audio.mp3"
    bad.write_bytes(b"nope")
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    with pytest.raises(RuntimeError, match="could not decode"):
        phase_refine.decode_mono(bad, shutil.which("ffmpeg") or "")
