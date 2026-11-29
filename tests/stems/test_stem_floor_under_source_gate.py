"""A stem from a source under 256 kbps passes the publication quality gate (STEM-17122).

Intent: a new user's 96 or 128 kbps MP3s get stems. The STEM-8686 quality floor
(256 kbps per part) and the #16735 publication gate (no part above the source's
own bitrate or bytes) disagreed for every source under 256 kbps, so the installed
app refused every stem for those tracks (acceptance of d8e65d131c77 on demon-llama,
Sat 28 Nov 2026). The floor now stops at the source's own rate.

[if] a 96 or 128 kbps source's encoded parts fail the publication gate [then] no stems publish, [else stop].

-Claude
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.stems import stem_size_policy as pol

PARTS = ("vocals", "drums", "bass", "other")
pytestmark = pytest.mark.requirement("STEM-17122")


@pytest.mark.parametrize(("source_kbps", "cap"), [(96.1, 96), (128.0, 128), (197.1, 192), (320.0, 256), (1411.2, 256)])
@pytest.mark.parametrize("part", PARTS)
def test_no_part_rate_exceeds_the_source_cap(source_kbps: float, cap: int, part: str) -> None:
    """[if] any part can encode above min(source kbps, 256) [then] the publication gate refuses it, [else stop]."""
    rung1 = pol.mp3_cbr_kbps_from_settings(pol.mp3_lame_settings_for_source_kbps(source_kbps))
    rates = pol.mp3_whole_set_step_down_kbps(rung1, pol.mp3_part_floor_kbps(part, source_kbps))
    assert max(rates) == cap
    assert min(rates) == min(cap, pol.MP3_PART_QUALITY_MIN_KBPS)


@pytest.mark.parametrize("part", PARTS)
def test_the_256_floor_still_holds_at_and_above_256_kbps(part: str) -> None:
    """[if] a 320 kbps source can get a part under 256 kbps [then] stems sound tinny again, [else stop]."""
    assert pol.mp3_part_floor_kbps(part, 320.0) == pol.mp3_part_floor_kbps(part) == 256


@pytest.mark.requires_audio_stack
@pytest.mark.parametrize("source_cbr", [96, 128])
def test_encoded_parts_of_a_low_bitrate_source_pass_the_publication_gate(tmp_path: Path, source_cbr: int) -> None:
    """[if] a real part encoded from a 96 or 128 kbps MP3 fails quality_violations [then] no stems publish, [else stop]."""
    import numpy as np

    from apps.stems.artifact_quality import quality_violations, read_audio_quality
    from apps.stems.stem_encode import encode_mp3, encode_part

    rate, frames = 44100, 44100 * 12
    rng = np.random.default_rng(11)
    audio = {p: (rng.standard_normal((frames, 2)) * 0.05).astype(np.float32) for p in PARTS}
    source_path = tmp_path / "source.mp3"
    encode_mp3(sum(audio.values()), rate, source_path, cbr_kbps=source_cbr)
    source = read_audio_quality(source_path)
    for part, samples in audio.items():
        out = tmp_path / f"{part}.mp3"
        encode_part(
            samples,
            rate,
            codec="mp3",
            part=part,
            mp3_settings=None,
            source_bytes=source.size_bytes,
            source_kbps=source.effective_kbps,
            out_path=out,
        )
        assert quality_violations(source, read_audio_quality(out)) == ()
