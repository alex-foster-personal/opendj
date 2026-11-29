"""Every MP3 stem part is encoded at or above the 256 kbps quality floor.

Intent: the deck plays stems that add back up to the track above 8 kHz. Under
STEM-8231 a 320 kbps source got 64-96 kbps parts whose LAME lowpass sits near
11 kHz, and 632 of 1,307 library bundles nulled under 6 dB against their source
in the 8-16 kHz band (PR #8424, STEMFID-01): the maintainer hears that as tinny.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from apps.stems import stem_size_policy as pol

PARTS = ("vocals", "drums", "bass", "other")
# apps.stems.stem_fidelity CFG.PASS_HIGH_NULL_DB (PR #8424): a bundle whose
# parts null at least this deep against the source in 8-16 kHz passes.
PASS_HIGH_NULL_DB = 10.0


@pytest.mark.requirement("STEM-8686")
@pytest.mark.parametrize("source_kbps", [256, 320, 896, 1411.2])
@pytest.mark.parametrize("part", PARTS)
def test_no_part_rung_or_step_down_goes_under_256_kbps(source_kbps: float, part: str) -> None:
    """[if] a part of a 256 kbps or better source can encode under 256 kbps [then] tinny null fails, [else stop].

    Under 256 kbps the source's own rate caps the part (STEM-17122,
    tests/stems/test_stem_floor_under_source_gate.py)."""
    rung1 = pol.mp3_cbr_kbps_from_settings(pol.mp3_lame_settings_for_source_kbps(source_kbps))
    rates = pol.mp3_whole_set_step_down_kbps(rung1, pol.mp3_part_floor_kbps(part, source_kbps))
    assert min(rates) >= pol.MP3_PART_QUALITY_MIN_KBPS == 256


@pytest.mark.requirement("STEM-8686")
def test_header_frame_floor_still_holds_under_the_quality_floor() -> None:
    """[if] the 64 kbps encoder-delay floor is dropped [then] parts play late, [else stop]."""
    assert pol.MP3_WHOLE_SET_MIN_KBPS == 64 <= pol.MP3_PART_QUALITY_MIN_KBPS


@pytest.mark.requirement("STEM-8686")
@pytest.mark.requires_audio_stack
def test_freshly_encoded_parts_sum_back_to_the_source_above_8_khz(tmp_path: Path) -> None:
    """[if] policy-rate parts null under 10 dB in 8-16 kHz [then] fidelity fails, [else stop]."""
    import numpy as np
    import soundfile as sf
    from scipy.signal import welch

    from apps.stems.stem_encode import encode_part

    rate, frames = 44100, 44100 * 8
    rng = np.random.default_rng(7)
    parts = {p: (rng.standard_normal((frames, 2)) * 0.08).astype(np.float32) for p in PARTS}
    source = sum(parts.values())
    decoded = []
    for part, audio in parts.items():
        encoded, _ = encode_part(
            audio,
            rate,
            codec="mp3",
            part=part,
            mp3_settings=None,
            source_bytes=1,
            source_kbps=320.0,
            out_path=tmp_path / f"{part}.mp3",
        )
        decoded.append(sf.read(io.BytesIO(encoded), dtype="float32")[0])
    n = min(frames, *(len(d) for d in decoded))
    residual = source[:n] - sum(d[:n] for d in decoded)

    def high_band(x: np.ndarray) -> float:
        freqs, psd = welch(x, fs=rate, nperseg=8192, axis=0)
        return float(psd.sum(axis=1)[(freqs >= 8000) & (freqs < 16000)].sum())

    assert 10 * np.log10(high_band(source[:n]) / high_band(residual)) >= PASS_HIGH_NULL_DB
