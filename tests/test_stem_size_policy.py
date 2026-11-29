"""Stem durable size vs source -- apps/stems/stem_size_policy.py.

WAV/FLAC-per-MP3 and fixed 192k Opus-per-stem both blow past the source.
These tests lock the input-aware bitrate split and the per-part size check.

Size-vs-source is a KPI/target, not a hard gate: assert_lossy_stems_not_
larger_than_source RETURNS a list of StemSizeViolation for any offending
part instead of raising -- the file is always kept. Only a genuine caller
contract bug (non-positive source_bytes/source_kbps, or no ladder rung
fits) still raises StemSizeError/ValueError.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from apps.stems.stem_size_policy import (
    MP3_CBR_LADDER,
    MP3_WHOLE_SET_MIN_KBPS,
    STEM_OUTPUT_CEILING_KBPS,
    STEM_PART_COUNT,
    MeasuredStemPart,
    SourceQuality,
    StemOutputSpec,
    StemSizeError,
    StemSizeViolation,
    UnknownSourceFormatError,
    assert_lossy_stems_not_larger_than_source,
    effective_bitrate_kbps,
    lossy_stem_exceeds_source,
    lossy_stem_size_ratio,
    mp3_cbr_kbps_from_settings,
    mp3_lame_settings_for_source_kbps,
    mp3_part_floor_kbps,
    mp3_rung2_cbr_kbps,
    mp3_whole_set_cbr_kbps,
    mp3_whole_set_step_down_kbps,
    opus_ffmpeg_audio_args,
    opus_kbps_per_stem,
    stem_output_codec_for_source_ext,
    stem_output_spec,
    stem_set_size_ratio,
    whole_set_part_budget_bytes,
)
from scripts import farm_stem_encode


def _probed_source(
    kbps: float,
    *,
    lossless: bool = False,
    sample_rate_hz: int = 44100,
    duration_s: float = 100.0,
    container: str = "mp3",
    codec: str = "mp3",
) -> SourceQuality:
    size_bytes = int(kbps * 1000 * duration_s / 8)
    return SourceQuality(
        container=container,
        codec=codec,
        lossless=lossless,
        sample_rate_hz=sample_rate_hz,
        bit_depth=16 if lossless else None,
        channels=2,
        duration_s=duration_s,
        size_bytes=size_bytes,
    )


# ----- bitrate from source ---------------------------------------------------
@pytest.mark.parametrize(
    "source_kbps,want",
    [
        (320, 80),  # warehouse mp3 -> four stems share the budget
        (256, 64),
        (192, 48),  # floor
        (128, 48),  # floor
        (64, 48),  # floor even when source/4 is lower
        (600, 128),  # cap: never one stem near a loud master alone
    ],
)
def test_opus_kbps_follows_source_with_floor_and_cap(source_kbps, want):
    assert opus_kbps_per_stem(source_kbps) == want


def test_opus_ffmpeg_args_carry_the_derived_bitrate():
    args = opus_ffmpeg_audio_args(320)
    assert args == ["-c:a", "libopus", "-b:a", "80k"]


@pytest.mark.parametrize(
    "source_kbps,want",
    [
        (320, 80),
        (256, 64),
        (192, 48),
        (128, 48),
        (64, 48),
        (600, 128),
    ],
)
def test_farm_opus_kbps_follows_source_with_floor_and_cap(source_kbps, want):
    assert farm_stem_encode.opus_kbps_per_stem(source_kbps) == want
    assert opus_kbps_per_stem(source_kbps) == want
    assert farm_stem_encode.opus_kbps_per_stem(source_kbps) == opus_kbps_per_stem(
        source_kbps
    )


def test_farm_opus_ffmpeg_args_carry_the_derived_bitrate():
    assert farm_stem_encode.opus_ffmpeg_audio_args(320) == [
        "-c:a",
        "libopus",
        "-b:a",
        "80k",
    ]
    assert farm_stem_encode.opus_ffmpeg_audio_args(320) == opus_ffmpeg_audio_args(320)


def test_effective_bitrate_matches_size_over_duration():
    # 320 kbps for 150 s => 320000*150/8 = 6_000_000 bytes
    assert effective_bitrate_kbps(6_000_000, 150.0) == pytest.approx(320.0)


_BITRATE_MIRROR_PAIRS = (
    (6_000_000, 150.0),
    (1, 1.0),
    (1_000, 0.25),
    (8_000_000, 200.0),
)


def test_farm_effective_bitrate_mirror_matches_policy():
    from scripts import farm_stem_encode as fse

    for size_bytes, duration_s in _BITRATE_MIRROR_PAIRS:
        assert fse.effective_bitrate_kbps(size_bytes, duration_s) == effective_bitrate_kbps(
            size_bytes, duration_s
        )


def test_farm_effective_bitrate_rejects_non_positive_like_policy():
    from scripts import farm_stem_encode as fse

    for size_bytes, duration_s, match in (
        (0, 1.0, "size_bytes"),
        (-1, 1.0, "size_bytes"),
        (1, 0.0, "duration_s"),
        (1, -0.5, "duration_s"),
    ):
        with pytest.raises(ValueError, match=match):
            effective_bitrate_kbps(size_bytes, duration_s)
        with pytest.raises(ValueError, match=match):
            fse.effective_bitrate_kbps(size_bytes, duration_s)


def test_farm_stem_size_policy_mirror_assert_includes_effective_bitrate():
    from scripts import farm_stem_encode as fse

    fse.assert_stem_size_policy_mirror_matches()


# ----- size check (KPI/target -- returns violations, never raises for a
#       genuine overage) ------------------------------------------------------
def test_each_lossy_stem_must_not_exceed_source_bytes():
    source = 6_000_000
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=source,
        part_sizes={
            "vocals": 1_500_000,
            "drums": 1_400_000,
            "bass": 900_000,
            "other": 1_600_000,
        },
        codec="opus",
    )
    assert violations == []


def test_lossy_stem_larger_than_source_is_recorded_not_raised():
    """Size-vs-source is a target: an offending part comes back as a
    StemSizeViolation, the caller keeps the file."""
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=6_000_000,
        part_sizes={"vocals": 6_000_001, "drums": 1, "bass": 1, "other": 1},
        codec="opus",
    )
    assert violations == [
        StemSizeViolation(
            name="vocals", part_bytes=6_000_001, source_bytes=6_000_000,
            ratio=pytest.approx(6_000_001 / 6_000_000),
        )
    ]


def test_flac_control_arm_skips_the_size_check():
    """FLAC is for SI-SDR / L rung; size vs MP3 is not the product constraint."""
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=1_000,
        part_sizes={
            "vocals": 50_000_000,
            "drums": 50_000_000,
            "bass": 50_000_000,
            "other": 50_000_000,
        },
        codec="flac",
    )
    assert violations == []


def test_assert_lossy_stems_rejects_non_positive_source_bytes():
    """A non-positive source_bytes is a caller contract bug, not a size
    target miss -- this still raises."""
    with pytest.raises(StemSizeError, match="source_bytes"):
        assert_lossy_stems_not_larger_than_source(
            source_bytes=0, part_sizes={"vocals": 1}, codec="mp3"
        )


def test_four_stems_at_policy_bitrate_are_zero_sum_with_source():
    """Sanity: 4 * (source_kbps/4) == source_kbps inside the floor/cap band."""
    assert opus_kbps_per_stem(320) * 4 == 320
    assert opus_kbps_per_stem(256) * 4 == 256


# ----- source format -> output codec (STEM-8231: MP3 for every known source) ---
@pytest.mark.parametrize(
    "source_ext,want",
    [
        (".flac", "mp3"),  # four FLAC parts cannot fit inside one source
        (".wav", "mp3"),
        (".aif", "mp3"),
        (".aiff", "mp3"),
        (".FLAC", "mp3"),  # case-insensitive
        (".mp3", "mp3"),
        (".m4a", "mp3"),
        (".MP3", "mp3"),  # case-insensitive
    ],
)
def test_output_codec_follows_source_lossless_vs_lossy(source_ext, want):
    assert stem_output_codec_for_source_ext(source_ext) == want


def test_unknown_source_extension_fails_fast():
    with pytest.raises(UnknownSourceFormatError, match=r"\.ogg"):
        stem_output_codec_for_source_ext(".ogg")


# ----- stem_output_spec: probed source -> one output target (#11440) ---------
@pytest.mark.requirement("STEM-12789")
def test_stem_output_spec_133kbps_mp3_is_128_cbr_not_flac() -> None:
    """[if] a 133 kbps MP3 source is probed [then] MP3 CBR 128 at min rate, not FLAC, [else stop]."""
    spec = stem_output_spec(_probed_source(133.0, sample_rate_hz=22050))
    assert isinstance(spec, StemOutputSpec)
    assert spec.codec == "mp3"
    assert spec.bitrate_mode == "cbr"
    assert spec.bitrate_kbps == 128
    assert spec.sample_rate_hz == 22050
    assert spec.codec != "flac"


@pytest.mark.requirement("STEM-12789")
def test_stem_output_spec_257kbps_vbr_mp3_is_256_cbr() -> None:
    """[if] a 257 kbps VBR MP3 source is probed [then] the spec is MP3 CBR 256 kbps, [else stop]."""
    spec = stem_output_spec(_probed_source(257.0))
    assert spec.bitrate_kbps == 256
    assert spec.codec == "mp3"


@pytest.mark.requirement("STEM-12789")
def test_stem_output_spec_16bit_wav_is_256_mp3_not_flac() -> None:
    """[if] a 16-bit WAV source is probed [then] MP3 CBR 256 kbps not FLAC, [else stop]."""
    src = _probed_source(900.0, lossless=True, container="wav", codec="pcm_s16le")
    spec = stem_output_spec(src)
    assert spec.codec == "mp3"
    assert spec.bitrate_kbps == STEM_OUTPUT_CEILING_KBPS
    assert spec.codec != "flac"


@pytest.mark.requirement("STEM-12789")
def test_stem_output_spec_refuses_unprobeable_and_under_32_kbps() -> None:
    """[if] unprobeable or k under 32 [then] raises before encode, [else stop]."""
    with pytest.raises(StemSizeError, match="unprobeable"):
        stem_output_spec(
            SourceQuality("unknown", "unknown", False, 44100, None, 2, 10.0, 1000)
        )
    with pytest.raises(StemSizeError, match="under the 32"):
        stem_output_spec(_probed_source(20.0))


@pytest.mark.requirement("STEM-12789")
@pytest.mark.parametrize(
    ("kbps", "lossless", "want_bitrate"),
    [
        (320.0, False, 256),
        (257.0, False, 256),
        (133.0, False, 128),
        (256.0, False, 256),
        (900.0, True, 256),
    ],
)
def test_stem_output_spec_parent_worked_examples(
    kbps: float, lossless: bool, want_bitrate: int
) -> None:
    """[if] parent #6573 worked example is probed [then] ladder rate matches, [else stop]."""
    container = "wav" if lossless else "mp3"
    codec = "pcm_s16le" if lossless else "mp3"
    spec = stem_output_spec(_probed_source(kbps, lossless=lossless, container=container, codec=codec))
    assert spec.bitrate_kbps == want_bitrate
    assert spec.codec == "mp3"


@pytest.mark.requirement("STEM-12789")
def test_farm_stem_output_spec_matches_policy_on_worked_examples() -> None:
    """[if] farm stem_output_spec drifts from policy [then] broken, [else stop]."""
    for kbps, lossless, container, codec in (
        (320.0, False, "mp3", "mp3"),
        (257.0, False, "mp3", "mp3"),
        (133.0, False, "mp3", "mp3"),
        (256.0, False, "m4a", "aac"),
        (900.0, True, "wav", "pcm_s16le"),
    ):
        fields = dict(
            kbps=kbps,
            lossless=lossless,
            container=container,
            codec=codec,
        )
        pol_spec = stem_output_spec(_probed_source(**fields))
        farm_src = _probed_source(**fields)
        farm_spec = farm_stem_encode.stem_output_spec(
            farm_stem_encode.SourceQuality(**farm_src.__dict__)
        )
        assert (
            pol_spec.codec,
            pol_spec.bitrate_kbps,
            pol_spec.bitrate_mode,
            pol_spec.sample_rate_hz,
        ) == (
            farm_spec.codec,
            farm_spec.bitrate_kbps,
            farm_spec.bitrate_mode,
            farm_spec.sample_rate_hz,
        )


# ----- STEM-8231 whole set <= track: rung 1 is a quarter of the source rate ---
@pytest.mark.parametrize(
    "source_ext,want",
    [
        (".flac", "mp3"),
        (".wav", "mp3"),
        (".aif", "mp3"),
        (".aiff", "mp3"),
        (".FLAC", "mp3"),
        (".mp3", "mp3"),
        (".m4a", "mp3"),
        (".MP3", "mp3"),
    ],
)
def test_farm_output_codec_matches_policy(source_ext, want):
    assert farm_stem_encode.stem_output_codec_for_source_ext(source_ext) == want
    assert (
        farm_stem_encode.stem_output_codec_for_source_ext(source_ext)
        == stem_output_codec_for_source_ext(source_ext)
    )


def test_farm_unknown_source_extension_fails_fast():
    with pytest.raises(ValueError, match=r"\.ogg"):
        farm_stem_encode.stem_output_codec_for_source_ext(".ogg")


# ----- RoFormer spike: mp3 settings from probed source bitrate --------------
@pytest.mark.parametrize(
    "source_kbps,want",
    [
        (320, "lame_256kbps_cbr"),  # STEM-8686: 80 per part was tinny, 256 wins
        (500, "lame_256kbps_cbr"),
        (319.99, "lame_256kbps_cbr"),
        (256, "lame_256kbps_cbr"),
        (197.1, "lame_192kbps_cbr"),  # STEM-17122: never above the source's own rate
        (128, "lame_128kbps_cbr"),
        (64, "lame_64kbps_cbr"),
        (896, "lame_256kbps_cbr"),  # a typical FLAC: 224 fits a quarter, the floor wins
        (1411.2, "lame_256kbps_cbr"),  # CD WAV: capped at the 256 kbps output ceiling (STEM-12789)
    ],
)
def test_mp3_settings_follow_source_bitrate(source_kbps, want):
    assert mp3_lame_settings_for_source_kbps(source_kbps) == want


@pytest.mark.parametrize("source_kbps", [32, 96, 128, 197.1, 255.99])
def test_no_part_rate_is_ever_under_the_64_kbps_floor(source_kbps):
    """[if] a part rate goes under 64 kbps [then] broken: the part carries no
    Info header and plays 13 to 25 ms late against its track."""
    assert mp3_whole_set_cbr_kbps(source_kbps) >= MP3_WHOLE_SET_MIN_KBPS == 64


@pytest.mark.parametrize(
    "rung1,want", [(80, (80, 64)), (64, (64,)), (128, (128, 112, 96, 80, 64))]
)
def test_the_safety_rung_steps_down_no_further_than_the_floor(rung1, want):
    assert mp3_whole_set_step_down_kbps(rung1) == want


@pytest.mark.parametrize(
    "part,rung1,want",
    [
        ("bass", 80, (256,)),  # rung 1 under the floor is lifted
        ("drums", 64, (256,)),
        ("drums", 320, (320, 256)),
        ("vocals", 320, (320, 256)),
        ("other", 256, (256,)),
    ],
)
def test_no_part_steps_down_under_the_256_kbps_quality_floor(part, rung1, want):
    """[if] any part can land under 256 kbps [then] broken: it nulls tinny (STEM-8686)."""
    assert mp3_whole_set_step_down_kbps(rung1, mp3_part_floor_kbps(part)) == want


def test_every_part_carries_the_256_kbps_quality_floor():
    assert {p: mp3_part_floor_kbps(p) for p in ("vocals", "drums", "bass", "other")} == {
        "vocals": 256, "drums": 256, "bass": 256, "other": 256,
    }


def test_mp3_settings_reject_non_positive_source_kbps():
    with pytest.raises(ValueError, match="source_kbps"):
        mp3_lame_settings_for_source_kbps(0)


@pytest.mark.parametrize(
    "source_kbps,want",
    [
        (320, "lame_256kbps_cbr"),  # STEM-8686: 80 per part was tinny, 256 wins
        (500, "lame_256kbps_cbr"),
        (319.99, "lame_256kbps_cbr"),
        (256, "lame_256kbps_cbr"),
        (197.1, "lame_192kbps_cbr"),  # STEM-17122: never above the source's own rate
        (128, "lame_128kbps_cbr"),
        (64, "lame_64kbps_cbr"),
        (896, "lame_256kbps_cbr"),  # a typical FLAC: 224 fits a quarter, the floor wins
        (1411.2, "lame_256kbps_cbr"),  # CD WAV: capped at the 256 kbps output ceiling (STEM-12789)
    ],
)
def test_farm_mp3_settings_follow_source_bitrate(source_kbps, want):
    assert farm_stem_encode.mp3_lame_settings_for_source_kbps(source_kbps) == want
    assert (
        farm_stem_encode.mp3_lame_settings_for_source_kbps(source_kbps)
        == mp3_lame_settings_for_source_kbps(source_kbps)
    )


def test_farm_mp3_settings_reject_non_positive_source_kbps():
    with pytest.raises(ValueError, match="source_kbps"):
        farm_stem_encode.mp3_lame_settings_for_source_kbps(0)


@pytest.mark.parametrize("cbr", MP3_CBR_LADDER)
def test_farm_sndfile_mp3_compression_matches_encoder(cbr):
    from apps.stems.stem_encode import sndfile_mp3_compression

    farm_val = farm_stem_encode.sndfile_mp3_compression(cbr)
    enc_val = sndfile_mp3_compression(cbr)
    assert farm_val == enc_val
    if cbr == 320:
        assert farm_val == 0.0
    if cbr == 32:
        assert farm_val == 0.999


@pytest.mark.parametrize("bad", [31, 321])
def test_farm_sndfile_mp3_compression_rejects_out_of_range(bad):
    from apps.stems.stem_encode import sndfile_mp3_compression

    with pytest.raises(ValueError, match="cbr_kbps"):
        farm_stem_encode.sndfile_mp3_compression(bad)
    with pytest.raises(ValueError, match="cbr_kbps"):
        sndfile_mp3_compression(bad)


@pytest.mark.parametrize(
    "source_bytes,want", [(1000, 250), (1003, 250), (4, 1), (3, 0)]
)
def test_each_part_budget_is_a_quarter_of_the_source(source_bytes, want):
    assert whole_set_part_budget_bytes(source_bytes) == want
    assert STEM_PART_COUNT * whole_set_part_budget_bytes(source_bytes) <= source_bytes


def test_part_budget_rejects_non_positive_source_bytes():
    with pytest.raises(StemSizeError):
        whole_set_part_budget_bytes(0)


def test_set_ratio_is_the_sum_of_parts_over_the_source():
    sizes = {"vocals": 100, "drums": 200, "bass": 300, "other": 400}
    assert stem_set_size_ratio(source_bytes=1000, part_sizes=sizes) == pytest.approx(1.0)
    assert stem_set_size_ratio(source_bytes=2000, part_sizes=sizes) == pytest.approx(0.5)


@pytest.mark.parametrize("settings,want", [("lame_80kbps_cbr", 80), ("lame_320kbps_cbr", 320)])
def test_settings_string_round_trips_to_its_cbr(settings, want):
    assert mp3_cbr_kbps_from_settings(settings) == want


@pytest.mark.parametrize("settings", ["lame_v0_vbr", "lame_81kbps_cbr", "flac", "lame_kbps_cbr"])
def test_a_settings_string_off_the_ladder_is_refused(settings):
    with pytest.raises(ValueError):
        mp3_cbr_kbps_from_settings(settings)


def test_mp3_stems_are_checked_the_same_as_opus():
    """mp3 durable stems share opus's "no bigger than source" TARGET (same
    violations-returned, not-raised, contract)."""
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=1_000_000,
        part_sizes={"vocals": 1_000_001, "instrumental": 1},
        codec="mp3",
    )
    assert [v.name for v in violations] == ["vocals"]


def test_mp3_stems_within_source_pass_the_check():
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=1_000_000,
        part_sizes={"vocals": 400_000, "instrumental": 900_000},
        codec="mp3",
    )
    assert violations == []


# ----- per-part size ratio ----------------------------------------------------
def test_lossy_stem_size_ratio_exact_match_is_one():
    assert lossy_stem_size_ratio(source_bytes=1_000_000, part_bytes=1_000_000) == 1.0


def test_lossy_stem_size_ratio_double_source_is_two():
    assert lossy_stem_size_ratio(source_bytes=1_000_000, part_bytes=2_000_000) == 2.0


def test_lossy_stem_size_ratio_rejects_non_positive_source_bytes():
    with pytest.raises(StemSizeError, match="source_bytes"):
        lossy_stem_size_ratio(source_bytes=0, part_bytes=1)


# ----- two-rung mp3 encode ladder --------------------------------------------
@pytest.mark.parametrize(
    "source_bytes,part_bytes,codec,want",
    [
        (1_000_000, 1_000_001, "mp3", True),  # over by one byte
        (1_000_000, 1_000_000, "mp3", False),  # exactly equal is not "exceeds"
        (1_000_000, 999_999, "mp3", False),
        (1_000_000, 2_000_000, "opus", True),
        (1_000, 50_000_000, "flac", False),  # control codec, never gated
        (1_000, 50_000_000, "wav", False),
    ],
)
def test_lossy_stem_exceeds_source(source_bytes, part_bytes, codec, want):
    assert (
        lossy_stem_exceeds_source(
            source_bytes=source_bytes, part_bytes=part_bytes, codec=codec
        )
        is want
    )


def test_lossy_stem_exceeds_source_rejects_non_positive_source_bytes():
    with pytest.raises(StemSizeError, match="source_bytes"):
        lossy_stem_exceeds_source(source_bytes=0, part_bytes=1, codec="mp3")


@pytest.mark.parametrize(
    "source_kbps,want",
    [
        (257, 256),  # the observed 23-track failure band (~257-262 kbps)
        (262, 256),
        (259.99, 256),
        (320, 320),  # native-320 sibling case: same rung as rung 1 (known limit)
        (500, 320),
        (300, 256),
        (250, 224),
        (200, 192),  # exact floor rung
        (192, 192),
    ],
)
def test_mp3_rung2_cbr_kbps_picks_nearest_ladder_rung_at_or_under_source(
    source_kbps, want
):
    assert mp3_rung2_cbr_kbps(source_kbps) == want


@pytest.mark.parametrize(
    ("source_kbps", "want"),
    [(191.99, 160), (160, 160), (128, 128), (127.9, 112), (96, 96), (33, 32), (32, 32)],
)
def test_mp3_rung2_cbr_kbps_covers_common_low_bitrate_sources(source_kbps: float, want: int):
    """A 128 kbps source is the commonest lossy rate in a DJ library: its rung 2
    is 128, never a raise after the GPU separation is already paid for."""
    assert mp3_rung2_cbr_kbps(source_kbps) == want


def test_mp3_rung2_cbr_kbps_raises_below_the_ladder_floor():
    """A source under 32 kbps (the MPEG-1 Layer III minimum) has no CBR rung."""
    with pytest.raises(StemSizeError, match="MP3_CBR_LADDER"):
        mp3_rung2_cbr_kbps(31.99)


def test_mp3_rung2_cbr_kbps_rejects_non_positive_source_kbps():
    with pytest.raises(ValueError, match="source_kbps"):
        mp3_rung2_cbr_kbps(0)


def test_mp3_cbr_ladder_is_descending_and_matches_rung1_cap():
    """MP3_CBR_LADDER's top rung must equal the rung-1 native CBR (both
    encode at the same 320 kbps ceiling) and stay strictly descending."""
    assert MP3_CBR_LADDER[0] == 320
    assert list(MP3_CBR_LADDER) == sorted(MP3_CBR_LADDER, reverse=True)


def test_ladder_decision_end_to_end_for_the_257_262kbps_failure_band():
    """Rung 1 (V0 VBR) has no ceiling, so it can land over source bytes;
    rung 2's chosen CBR must genuinely fit under the source's own kbps."""
    source_kbps = 260.0
    source_bytes = 6_000_000  # ~184.6s at 260 kbps
    rung1_bytes = 6_050_000  # observed shape: V0 landed slightly over source
    assert lossy_stem_exceeds_source(
        source_bytes=source_bytes, part_bytes=rung1_bytes, codec="mp3"
    )
    rung2_cbr = mp3_rung2_cbr_kbps(source_kbps)
    assert rung2_cbr == 256
    assert rung2_cbr < source_kbps  # the guarantee the module docstring claims


def test_ladder_decision_still_records_a_target_miss_if_rung2_is_not_enough():
    """Even at the terminal rung, an overage is recorded, never raised."""
    violations = assert_lossy_stems_not_larger_than_source(
        source_bytes=1_000_000,
        part_sizes={"vocals": 1_000_050, "instrumental": 900_000},
        codec="mp3",
    )
    assert len(violations) == 1
    assert violations[0].name == "vocals"
    assert violations[0].ratio > 1.0


# ----- measured orderings ----------------------------------------------------
# Two REAL orderings that point in opposite directions. Both are pinned here
# because tonight's fleet work read the first one as refuting the second.
#
#   source_bytes  -- this library's own files. stable_id looked up in
#     private-path-redacted, then stat()ed on disk Mon 31 Aug 2026 UTC; all three
#     were resident (st_blocks > 0), not iCloud dataless placeholders.
#   bundle MB and 4-way decode ms -- private-path-redacted
#     (three real htdemucs_ft bundles, 4-way concurrent decodeAudioData,
#     median of 3, system WKWebView on an M2 Pro, frame-count checked).
#
# No synthesized audio, and no estimated or remembered figure, appears below.
# Denominator, stated plainly: n = 3 bundles, all three separated from .mp3
# sources. This is the whole measured set, not a sample of a larger one.


@dataclass(frozen=True)
class MeasuredBundle:
    """One real bundle: its source file, its two encodings, their decode cost."""

    bundle_id: str
    source_bytes: int
    flac_bundle_mb: float
    mp3_bundle_mb: float
    flac_4way_decode_ms: int
    mp3_4way_decode_ms: int

    def mean_part_bytes(self, bundle_mb: float) -> int:
        """Mean bytes per stem part: the bundle total split across its parts."""
        return round(bundle_mb * 1_000_000 / STEM_PART_COUNT)


MEASURED_BUNDLES: tuple[MeasuredBundle, ...] = (
    MeasuredBundle("00cdd855", 14_434_742, 85.2, 52.6, 1459, 2193),
    MeasuredBundle("04c2391a", 18_394_317, 122.4, 64.9, 1942, 2529),
    MeasuredBundle("077d5bf1", 12_026_650, 108.5, 47.7, 1372, 1809),
)


@pytest.mark.parametrize("bundle", MEASURED_BUNDLES, ids=lambda b: b.bundle_id)
def test_mp3_stems_decode_slower_than_flac_stems(bundle):
    """ORDERING 1 (decode time): the lossy rung is the SLOW one.

    This is the Q18 finding. It is real, and this test exists so nobody
    re-derives it as news a third time. It is NOT a statement about
    stem_size_policy, which does not rank codecs by speed at all.
    """
    assert bundle.mp3_4way_decode_ms > bundle.flac_4way_decode_ms


def test_mp3_decode_penalty_sits_in_the_measured_1_3x_to_1_5x_band():
    """The magnitude, pinned, so a later 'it is about the same' cannot stand."""
    ratios = [b.mp3_4way_decode_ms / b.flac_4way_decode_ms for b in MEASURED_BUNDLES]
    assert min(ratios) == pytest.approx(1.30, abs=0.02)
    assert max(ratios) == pytest.approx(1.50, abs=0.02)


@pytest.mark.parametrize("bundle", MEASURED_BUNDLES, ids=lambda b: b.bundle_id)
def test_lossy_source_keeps_the_mp3_rung_because_flac_parts_blow_the_size_target(
    bundle,
):
    """ORDERING 2 (bytes, the axis this module actually governs): mp3 wins.

    Being slower to decode must NOT flip the codec choice. On all three real
    sources the mean flac part lands OVER the source file while the mean mp3
    part stays under it, so 'fix' the decode cost by handing lossy sources a
    flac rung and the bundle-larger-than-source bug comes straight back.

    codec="mp3" is passed for both arms deliberately: it is the size-gated
    codec, so the check actually evaluates. Asking the same question with
    codec="flac" is the subject of the next test.
    """
    assert stem_output_codec_for_source_ext(".mp3") == "mp3"

    flac_part = bundle.mean_part_bytes(bundle.flac_bundle_mb)
    mp3_part = bundle.mean_part_bytes(bundle.mp3_bundle_mb)

    assert (
        lossy_stem_exceeds_source(
            source_bytes=bundle.source_bytes, part_bytes=flac_part, codec="mp3"
        )
        is True
    )
    assert (
        lossy_stem_exceeds_source(
            source_bytes=bundle.source_bytes, part_bytes=mp3_part, codec="mp3"
        )
        is False
    )


@pytest.mark.parametrize("bundle", MEASURED_BUNDLES, ids=lambda b: b.bundle_id)
def test_a_flac_rung_for_a_lossy_source_would_also_silence_the_size_check(bundle):
    """The second, quieter cost of flipping: flac is a CONTROL codec, exempt
    from the size target. So a flipped policy would not merely ship oversized
    bundles, it would stop MEASURING that they are oversized -- the same bytes
    that report a violation under mp3 report nothing at all under flac.
    """
    flac_part = bundle.mean_part_bytes(bundle.flac_bundle_mb)

    assert (
        lossy_stem_exceeds_source(
            source_bytes=bundle.source_bytes, part_bytes=flac_part, codec="flac"
        )
        is False
    )
    assert (
        assert_lossy_stems_not_larger_than_source(
            source_bytes=bundle.source_bytes,
            part_sizes={"vocals": flac_part},
            codec="flac",
        )
        == []
    )
    assert (
        len(
            assert_lossy_stems_not_larger_than_source(
                source_bytes=bundle.source_bytes,
                part_sizes={"vocals": flac_part},
                codec="mp3",
            )
        )
        == 1
    )


# ----- the publish gate's pure core (#9664) -----------------------------------


def _measured(kbps: float, *, container: str = "mp3", seconds: float = 4.0) -> MeasuredStemPart:
    return MeasuredStemPart(container=container, size_bytes=int(kbps * 1000 * seconds / 8), duration_s=seconds)


def _set(rates: dict[str, float], container: str = "mp3") -> dict[str, MeasuredStemPart]:
    return {part: _measured(kbps, container=container) for part, kbps in rates.items()}


_COMPLIANT_320 = {"vocals": 256, "other": 256, "bass": 256, "drums": 256}
_SOURCE_320_BYTES = 320 * 1000 * 4 // 8
_SOURCE_128_BYTES = 128 * 1000 * 4 // 8


@pytest.mark.requirement("STEM-8231")
@pytest.mark.parametrize(("kbps", "rung"), [(66, 64), (101, 96), (84, 80), (88, 96), (330, 320)])
def test_nearest_mp3_cbr_kbps_classifies_a_measured_rate(kbps: float, rung: int) -> None:
    """[if] nearest_mp3_cbr_kbps mis-classifies a measured rate [then] broken, [else stop]."""
    from apps.stems.stem_size_policy import nearest_mp3_cbr_kbps

    assert nearest_mp3_cbr_kbps(kbps) == rung


@pytest.mark.requirement("STEM-8231")
def test_stem_set_breaches_catches_every_breach_and_passes_compliant_sets() -> None:
    """[if] stem_set_breaches misses a breach or flags a compliant set [then] broken, [else stop]."""
    from apps.stems.stem_size_policy import StemSizeError, stem_set_breaches

    def breaches(expected: str, declared: str, source: int | None, parts: dict) -> list[str]:
        return stem_set_breaches(expected_codec=expected, declared_codec=declared, source_bytes=source, parts=parts)

    assert breaches("mp3", "mp3", _SOURCE_320_BYTES, _set(_COMPLIANT_320)) == []
    assert any("declares flac" in b for b in breaches("mp3", "flac", _SOURCE_320_BYTES, _set(_COMPLIANT_320)))
    flac_parts = _set(dict.fromkeys(_COMPLIANT_320, 900), container="flac")
    assert any("vocals is flac" in b for b in breaches("mp3", "mp3", _SOURCE_320_BYTES, flac_parts))
    assert breaches("flac", "flac", None, flac_parts) == []
    low_vocals = _set(_COMPLIANT_320 | {"vocals": 48})
    assert breaches("mp3", "mp3", _SOURCE_320_BYTES, low_vocals) == [
        "vocals measures 48 kbps, under its 256 kbps floor"
    ]
    assert any(
        "drums measures 64" in b
        for b in breaches("mp3", "mp3", _SOURCE_320_BYTES, _set(_COMPLIANT_320 | {"drums": 64}))
    )
    over = breaches("mp3", "mp3", _SOURCE_320_BYTES, _set(dict.fromkeys(_COMPLIANT_320, 320)))
    assert len(over) == 4 and all("budget" in b for b in over)
    floor_forced = _set(dict.fromkeys(_COMPLIANT_320, 128))
    assert breaches("mp3", "mp3", _SOURCE_128_BYTES, floor_forced) == []
    above_source = breaches("mp3", "mp3", _SOURCE_128_BYTES, _set(_COMPLIANT_320))
    assert len(above_source) == 4 and all("above its 128 kbps floor" in b for b in above_source)
    assert breaches("opus", "opus", _SOURCE_320_BYTES, _set(_COMPLIANT_320, container="opus"))
    with pytest.raises(StemSizeError):
        breaches("mp3", "mp3", None, _set(_COMPLIANT_320))


@pytest.mark.requirement("STEM-8231")
def test_assert_stem_set_publishable_raises_a_value_error_naming_every_breach() -> None:
    """[if] assert_stem_set_publishable omits a breach or wrong error type [then] broken, [else stop]."""
    from apps.stems.stem_size_policy import StemQualityError, assert_stem_set_publishable

    with pytest.raises(StemQualityError) as caught:
        assert_stem_set_publishable(
            expected_codec="mp3",
            declared_codec="mp3",
            source_bytes=_SOURCE_320_BYTES,
            parts=_set(_COMPLIANT_320 | {"vocals": 48, "drums": 64}),
        )
    assert isinstance(caught.value, ValueError)
    assert "vocals measures 48" in str(caught.value) and "drums measures 64" in str(caught.value)
    assert "256 kbps floor" in str(caught.value)
