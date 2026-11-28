"""Library-shaped PARITY-01 payloads. Real dicts, not mocked APIs.

A payload is the extract the scorer reads: present-or-not, rekordbox ground
truth per lane, and our own analysis when it exists. Tests build these by
hand so a figure's denominator is a count the test can name, never a hidden
default.
"""

from __future__ import annotations

from typing import Any

from tests.parity.payload_builders import (
    DJMD_CONTENT_LIVE_TOTAL,
    MEASURED_AT,
    TRACKS_ROWS_TOTAL,
    _ramp,
    _triband,
    hot_cue,
    payload,
    track,
)
from tests.parity.payloads_waveform import round1_waveform_fixture

__all__ = [
    "DJMD_CONTENT_LIVE_TOTAL",
    "MEASURED_AT",
    "TRACKS_ROWS_TOTAL",
    "_ramp",
    "_triband",
    "hot_cue",
    "payload",
    "round0_fixture",
    "round1_fixture",
    "round1_phrase_fixture",
    "round1_vocal_fixture",
    "round1_waveform_fixture",
    "track",
]


def round0_fixture() -> dict[str, Any]:
    """Eight present tracks covering the first-round BPM and Key cases.

    Named so the round-0 log can point at a fixture the tests also score.
    """
    return payload(
        [
            track("exact-128"),
            track(
                "exact-key-c",
                rb_key_scale_name="C",
                own_key_camelot="8B",
                own_key_openkey="1d",
            ),
            track("bpm-within-0.1", own_bpm=128.08),
            track("bpm-octave-half", own_bpm=64.0),
            track(
                "key-relative",
                rb_key_scale_name="C",
                own_key_camelot="8A",
                own_key_openkey="1m",
            ),
            track("missing-rb-bpm", rb_bpm_x100=None),
            track("missing-rb-key", rb_key_scale_name=None),
            track("no-own-bpm", own_bpm=None),
            track("no-own-key", own_key_camelot=None, own_key_openkey=None),
            track("ungradable-key-all", rb_key_scale_name="All"),
            track("absent-audio", present=False),
        ],
        round_n=0,
        include_parity_round=True,
        include_vocal_fields=True,
    )


def round1_fixture() -> dict[str, Any]:
    """Cue lane cases for PARITY-01 round 1 (``fixtures/round1.json``)."""
    cue_a_1000 = hot_cue(1000, index=0)
    cue_a_5000 = hot_cue(5000, index=0)
    cue_2000 = hot_cue(2000, index=0)
    cue_2000_named = hot_cue(2000, index=0, name="drop")
    own_proposal = hot_cue(3000, index=None, name="intro")

    return payload(
        [
            track(
                "cue-db-exact",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cues_db=[cue_a_1000],
                own_cues=[cue_a_1000],
                rb_cues_pcob=[],
                rb_cues_pco2=[],
            ),
            track(
                "cue-db-disagree",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cues_db=[cue_a_1000],
                own_cues=[cue_a_5000],
                rb_cues_pcob=[],
                rb_cues_pco2=[],
            ),
            track(
                "cue-db-no-own",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cues_db=[cue_a_1000],
                own_cues=None,
                rb_cues_pcob=[],
                rb_cues_pco2=[],
            ),
            track(
                "cue-db-missing",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cue_db=False,
                own_cues=[own_proposal],
                rb_cues_pcob=[],
                rb_cues_pco2=[],
            ),
            track(
                "cue-anlz-pcob-exact",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cue_db=False,
                own_cues=[cue_2000],
                rb_cues_pcob=[cue_2000],
                rb_cues_pco2=[cue_2000_named],
            ),
            track(
                "cue-anlz-unreadable-ext",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cue_db=False,
                own_cues=[cue_2000],
                rb_cues_pcob=[cue_2000],
                rb_ext_readable=False,
            ),
            track(
                "cue-anlz-empty",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_cue_db=False,
                own_cues=[],
                rb_cues_pcob=[],
                rb_cues_pco2=[],
            ),
            track("absent-audio", present=False),
        ],
        round_n=1,
    )


def round1_vocal_fixture() -> dict[str, Any]:
    """Round 1 vocal PVDI cases on the same BPM/Key rows as round 0."""
    return payload(
        [
            track(
                "exact-128",
                rb_pvdi=True,
                rb_vocal_regions=[{"start_s": 10.0, "end_s": 90.0}],
                own_vocal_regions=[{"start_s": 10.5, "end_s": 89.5}],
                duration_s=100.0,
            ),
            track(
                "exact-key-c",
                rb_key_scale_name="C",
                own_key_camelot="8B",
                own_key_openkey="1d",
                rb_pvdi=True,
                rb_vocal_regions=[],
                own_vocal_regions=[],
                duration_s=100.0,
            ),
            track(
                "bpm-within-0.1",
                own_bpm=128.08,
                rb_pvdi=True,
                rb_vocal_regions=[{"start_s": 0.0, "end_s": 30.0}],
                own_vocal_regions=[{"start_s": 70.0, "end_s": 100.0}],
                duration_s=100.0,
            ),
            track(
                "bpm-octave-half",
                own_bpm=64.0,
                rb_pvdi=True,
                rb_vocal_regions=[],
                own_vocal_regions=[{"start_s": 20.0, "end_s": 80.0}],
                duration_s=100.0,
            ),
            track(
                "key-relative",
                rb_key_scale_name="C",
                own_key_camelot="8A",
                own_key_openkey="1m",
                rb_pvdi=True,
                rb_vocal_regions=[{"start_s": 5.0, "end_s": 40.0}],
                own_vocal_regions=[{"start_s": 6.0, "end_s": 38.0}],
            ),
            track("missing-rb-bpm", rb_bpm_x100=None, rb_pvdi=False),
            track("missing-rb-key", rb_key_scale_name=None, rb_pvdi=False),
            track(
                "no-own-bpm",
                own_bpm=None,
                rb_pvdi=True,
                rb_vocal_regions=[{"start_s": 5.0, "end_s": 50.0}],
                own_vocal_regions=None,
            ),
            track(
                "no-own-key",
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pvdi=True,
                rb_vocal_regions=[{"start_s": 15.0, "end_s": 60.0}],
                own_vocal_regions=[{"start_s": 15.0, "end_s": 58.0}],
                duration_s=100.0,
            ),
            track("ungradable-key-all", rb_key_scale_name="All", rb_pvdi=False),
            track("absent-audio", present=False),
        ],
        round_n=1,
        include_parity_round=True,
        include_vocal_fields=True,
    )


_REFERENCE_PHRASES: list[dict[str, Any]] = [
    {"start_s": 0.0, "end_s": 16.0, "kind": 2, "mood": 2},
    {"start_s": 16.0, "end_s": 32.0, "kind": 4, "mood": 2},
]


def _shift_phrases(phrases: list[dict[str, Any]], delta_s: float) -> list[dict[str, Any]]:
    return [
        {
            "start_s": p["start_s"] + delta_s,
            "end_s": p["end_s"] + delta_s,
            "kind": p["kind"],
            "mood": p["mood"],
        }
        for p in phrases
    ]


def round1_phrase_fixture() -> dict[str, Any]:
    """Six present rows exercising phrase classification and boundary bands."""
    return payload(
        [
            track(
                "phrase-exact",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=True,
                rb_phrases=_REFERENCE_PHRASES,
                own_phrases=_REFERENCE_PHRASES,
            ),
            track(
                "phrase-shift-0.4",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=True,
                rb_phrases=_REFERENCE_PHRASES,
                own_phrases=_shift_phrases(_REFERENCE_PHRASES, 0.4),
            ),
            track(
                "phrase-shift-2.0",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=True,
                rb_phrases=_REFERENCE_PHRASES,
                own_phrases=_shift_phrases(_REFERENCE_PHRASES, 2.0),
            ),
            track(
                "phrase-kind-miss",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=True,
                rb_phrases=_REFERENCE_PHRASES,
                own_phrases=[
                    {"start_s": 0.0, "end_s": 16.0, "kind": 99, "mood": 2},
                    {"start_s": 16.0, "end_s": 32.0, "kind": 88, "mood": 2},
                ],
            ),
            track(
                "phrase-no-own",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=True,
                rb_phrases=_REFERENCE_PHRASES,
            ),
            track(
                "phrase-missing-pssi",
                rb_bpm_x100=None,
                own_bpm=None,
                rb_key_scale_name=None,
                own_key_camelot=None,
                own_key_openkey=None,
                rb_pssi=False,
                own_phrases=_REFERENCE_PHRASES,
            ),
        ],
    )
