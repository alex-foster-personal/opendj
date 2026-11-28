"""Library-shaped PARITY-01 payloads. Real dicts, not mocked APIs.

A payload is the extract the scorer reads: present-or-not, rekordbox ground
truth per lane, and our own analysis when it exists. Tests build these by
hand so a figure's denominator is a count the test can name, never a hidden
default.
"""

from __future__ import annotations

from typing import Any

MEASURED_AT = "Fri 11 Sep 2026"

# The two library-wide totals PARITY-01 forbids as a figure's denominator.
# They include roughly 7800 rows with no audio to analyze.
TRACKS_ROWS_TOTAL = 9986
DJMD_CONTENT_LIVE_TOTAL = 10479


def hot_cue(
    in_ms: int,
    *,
    index: int | None = 0,
    name: str | None = None,
    kind: str = "hot",
    color_rgb: list[int] | None = None,
    loop_length_msec: int | None = None,
) -> dict[str, Any]:
    """One cue object in the PARITY-01 extract shape."""
    return {
        "in_ms": in_ms,
        "kind": kind,
        "index": index,
        "name": name,
        "color_rgb": color_rgb,
        "loop_length_msec": loop_length_msec,
    }


def track(
    stable_id: str,
    *,
    present: bool = True,
    rb_bpm_x100: int | None = 12800,
    own_bpm: float | None = 128.0,
    rb_key_scale_name: str | None = "Am",
    own_key_camelot: str | None = "8A",
    own_key_openkey: str | None = "1m",
    rb_pssi: bool = False,
    rb_phrases: list[dict[str, Any]] | None = None,
    own_phrases: list[dict[str, Any]] | None = None,
    rb_cue_db: bool | None = None,
    rb_cues_db: list[dict[str, Any]] | None = None,
    own_cues: list[dict[str, Any]] | None = None,
    rb_cues_pcob: list[dict[str, Any]] | None = None,
    rb_cues_pco2: list[dict[str, Any]] | None = None,
    rb_ext_readable: bool = True,
    rb_pvdi: bool = False,
    rb_pwav: list[float] | None = None,
    rb_pwv2: list[float] | None = None,
    rb_pwv3: list[float] | None = None,
    rb_pwv4_luminance: list[float] | None = None,
    rb_pwv5: list[float] | None = None,
    rb_pwv6: dict[str, list[float]] | None = None,
    rb_pwv7: dict[str, list[float]] | None = None,
    own_preview: list[float] | None = None,
    own_detail: list[float] | None = None,
    own_triband: dict[str, list[float]] | None = None,
    include_waveform: bool = False,
    rb_vocal_regions: list[dict[str, float]] | None = None,
    own_vocal_regions: list[dict[str, float]] | None = None,
    duration_s: float | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """One library-shaped row. Absent fields stay explicit None, never defaulted later."""
    row: dict[str, Any] = {
        "stable_id": stable_id,
        "present": present,
        "rb_bpm_x100": rb_bpm_x100,
        "own_bpm": own_bpm,
        "rb_key_scale_name": rb_key_scale_name,
        "own_key_camelot": own_key_camelot,
        "own_key_openkey": own_key_openkey,
        "rb_pssi": rb_pssi,
        "rb_ext_readable": rb_ext_readable,
        "rb_pvdi": rb_pvdi,
    }
    if rb_vocal_regions is not None or own_vocal_regions is not None or duration_s is not None:
        row["rb_vocal_regions"] = rb_vocal_regions
        row["own_vocal_regions"] = own_vocal_regions
        row["duration_s"] = duration_s
    if include_waveform:
        row.update(
            {
                "rb_pwav": rb_pwav,
                "rb_pwv2": rb_pwv2,
                "rb_pwv3": rb_pwv3,
                "rb_pwv4_luminance": rb_pwv4_luminance,
                "rb_pwv5": rb_pwv5,
                "rb_pwv6": rb_pwv6,
                "rb_pwv7": rb_pwv7,
                "own_preview": own_preview,
                "own_detail": own_detail,
                "own_triband": own_triband,
            }
        )
    if rb_phrases is not None:
        row["rb_phrases"] = rb_phrases
    if own_phrases is not None:
        row["own_phrases"] = own_phrases
    if rb_cues_db is not None:
        row["rb_cues_db"] = rb_cues_db
        row["rb_cue_db"] = bool(rb_cues_db)
    elif rb_cue_db is not None:
        row["rb_cue_db"] = rb_cue_db
    else:
        row["rb_cue_db"] = False
    if own_cues is not None:
        row["own_cues"] = own_cues
    if rb_cues_pcob is not None:
        row["rb_cues_pcob"] = rb_cues_pcob
    if rb_cues_pco2 is not None:
        row["rb_cues_pco2"] = rb_cues_pco2
    row.update(extra)
    return row


def payload(
    tracks: list[dict[str, Any]],
    *,
    measured_at: str = MEASURED_AT,
    round_n: int | None = None,
    include_parity_round: bool = False,
    include_vocal_fields: bool = False,
) -> dict[str, Any]:
    """A scorable extract. Population totals are recorded so a scorer that
    divides by them can be caught; they are not the lane denominators.
    """
    if include_vocal_fields:
        for row in tracks:
            row.setdefault("rb_vocal_regions", None)
            row.setdefault("own_vocal_regions", None)
            row.setdefault("duration_s", None)
    body: dict[str, Any] = {
        "schema": 1,
        "measured_at": measured_at,
        "population": {
            "present": sum(1 for row in tracks if row["present"]),
            "tracks_rows": TRACKS_ROWS_TOTAL,
            "djmd_content_live": DJMD_CONTENT_LIVE_TOTAL,
        },
        "tracks": tracks,
    }
    if round_n is not None:
        body["round"] = round_n
        if include_parity_round:
            body["parity_round"] = round_n
    return body


def _ramp(n: int = 8, *, start: float = 0.1, step: float = 0.1) -> list[float]:
    return [round(start + index * step, 4) for index in range(n)]


def _triband(
    n: int = 8,
    *,
    low_start: float = 0.1,
    mid_start: float = 0.2,
    high_start: float = 0.3,
    step: float = 0.1,
) -> dict[str, list[float]]:
    return {
        "low": [round(low_start + index * step, 4) for index in range(n)],
        "mid": [round(mid_start + index * step, 4) for index in range(n)],
        "high": [round(high_start + index * step, 4) for index in range(n)],
    }
