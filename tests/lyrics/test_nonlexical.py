"""Regression tests for apps/lyrics/nonlexical.py (round 4b).

- if the detector misses the CHRISTMAS_AVEC_TOI oh/ah spans or the Pure_Mids aw/ah runs then broken
- if the detector flags ordinary lyrics (articles 'la'/'da', isolated 'oh',
  short bursts) then broken
- if star replacement targets the wrong positions or accepts malformed starred lists then broken
- if interpolation timings drift, edge fallbacks go silent, or count mismatches pass then broken
"""

from __future__ import annotations

import pytest

from apps.lyrics.jamendo import DEFAULT_DATASET_DIR
from apps.lyrics.nonlexical import (
    STAR_TOKEN,
    detect_nonlexical_runs,
    interpolate_run_words,
    replace_run_tokens_with_stars,
)

_dataset_missing = not (DEFAULT_DATASET_DIR / "JamendoLyrics.csv").is_file()


def _load_words(name: str) -> list[str]:
    raw = (DEFAULT_DATASET_DIR / "lyrics" / f"{name}.words.txt").read_text(encoding="utf-8")
    return [w for w in raw.split("\n") if w.strip()]


# ----- detector: dataset-backed positives ------------------------------------


@pytest.mark.skipif(_dataset_missing, reason="JamendoLyrics dataset not pulled")
def test_christmas_oh_ah_spans_detected() -> None:
    """The three tagged spans in annotations/jamendolyrics.yaml, exactly."""
    runs = detect_nonlexical_runs(_load_words("CHRISTMAS_AVEC_TOI_-_imfreshyourepretty"))
    assert runs == [range(32), range(112, 144), range(264, 312)], (
        "if the CHRISTMAS oh/ah spans (words 0-31, 112-143, 264-311) drift then broken"
    )


@pytest.mark.skipif(_dataset_missing, reason="JamendoLyrics dataset not pulled")
def test_pure_mids_aw_ah_runs_detected() -> None:
    """The 14-word aw/ah run from the Round 3a autopsy (words 58-71) + its repeat."""
    runs = detect_nonlexical_runs(_load_words("Pure_Mids_-_The_Leader"))
    assert range(58, 72) in runs, "if the autopsied aw/ah run (words 58-71) is missed then broken"
    assert runs == [range(58, 72), range(100, 114)]


@pytest.mark.skipif(_dataset_missing, reason="JamendoLyrics dataset not pulled")
def test_corpus_flag_rate_stays_bounded() -> None:
    """Guard against a vocab change silently flagging ordinary lyrics corpus-wide."""
    total = flagged = 0
    for path in sorted((DEFAULT_DATASET_DIR / "lyrics").glob("*.words.txt")):
        words = [w for w in path.read_text(encoding="utf-8").split("\n") if w.strip()]
        total += len(words)
        flagged += sum(len(r) for r in detect_nonlexical_runs(words))
    assert total > 20000, "if the corpus shrank then the bound below is meaningless"
    assert flagged >= 126, "if the known positives (CHRISTMAS 112 + Pure_Mids 14) vanish then broken"
    assert flagged / total < 0.03, f"if >3% of the corpus is flagged ({flagged}/{total}) the detector eats real lyrics"


# ----- detector: synthetic cases ----------------------------------------------


def test_detects_repetition_and_elongation_variants() -> None:
    assert detect_nonlexical_runs(["pa", "papapa", "pa", "pa"]) == [range(4)]
    assert detect_nonlexical_runs(["ohhh", "aaah", "whoa", "mmm", "hmm"]) == [range(5)]
    assert detect_nonlexical_runs(["oh-oh", "na-na-na", "la-la", "sha-la-la"]) == [range(4)]
    assert detect_nonlexical_runs(["Oh,", "AH!", "(ooh)", "ahha"]) == [range(4)]


def test_run_boundaries_and_multiple_runs() -> None:
    words = ["hello", "oh", "ah", "oh", "ah", "world", "na", "na", "na", "na"]
    assert detect_nonlexical_runs(words) == [range(1, 5), range(6, 10)]
    assert detect_nonlexical_runs(["oh", "ah", "oh", "ah"]) == [range(4)]  # whole song
    assert detect_nonlexical_runs([]) == []


def test_ordinary_lyrics_not_flagged() -> None:
    assert detect_nonlexical_runs(["i", "love", "you", "baby", "tonight"]) == []
    # Romance articles / function words that share surface with vocalizations:
    assert detect_nonlexical_runs(["la", "vida", "la", "noche", "la", "bomba"]) == []
    assert detect_nonlexical_runs(["da", "ist", "das", "haus", "da", "oben"]) == []
    # A short burst (< 4) inside ordinary lyrics stays lexical:
    assert detect_nonlexical_runs(["oh", "oh", "oh", "darling", "oh", "yes"]) == []
    # Vocab words interleaved with real words never form a run:
    assert detect_nonlexical_runs(["oh", "baby", "oh", "baby", "oh", "baby", "oh"]) == []
    # 'yeah' chains are deliberately lexical (they align fine):
    assert detect_nonlexical_runs(["yeah", "yeah", "yeah", "yeah", "yeah"]) == []


# ----- star replacement -------------------------------------------------------


def test_replace_segment_star_positions() -> None:
    words = ["w0", "w1", "w2", "w3"]
    tokens = [STAR_TOKEN, "t0", STAR_TOKEN, "t1", STAR_TOKEN, "t2", STAR_TOKEN, "t3"]
    text = [STAR_TOKEN, "w0", STAR_TOKEN, "w1", STAR_TOKEN, "w2", STAR_TOKEN, "w3"]
    tokens_out, text_out = replace_run_tokens_with_stars(tokens, text, 4, "segment", [range(1, 3)])
    assert tokens_out == [STAR_TOKEN, "t0", STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, "t3"]
    assert text_out == [STAR_TOKEN, "w0", STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, "w3"]
    assert tokens == [STAR_TOKEN, "t0", STAR_TOKEN, "t1", STAR_TOKEN, "t2", STAR_TOKEN, "t3"], (
        "if the input lists are mutated then broken"
    )
    assert words == ["w0", "w1", "w2", "w3"]


def test_replace_edges_star_positions() -> None:
    tokens = [STAR_TOKEN, "t0", "t1", "t2", "t3", STAR_TOKEN]
    text = [STAR_TOKEN, "w0", "w1", "w2", "w3", STAR_TOKEN]
    tokens_out, text_out = replace_run_tokens_with_stars(tokens, text, 4, "edges", [range(2)])
    assert tokens_out == [STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, "t2", "t3", STAR_TOKEN]
    assert text_out == [STAR_TOKEN, STAR_TOKEN, STAR_TOKEN, "w2", "w3", STAR_TOKEN]


def test_replace_rejects_malformed_inputs() -> None:
    good = [STAR_TOKEN, "t0", STAR_TOKEN, "t1"]
    with pytest.raises(ValueError, match="expected 4"):
        replace_run_tokens_with_stars([*good, "extra"], [*good, "extra"], 2, "segment", [])
    with pytest.raises(ValueError, match="unknown star_frequency"):
        replace_run_tokens_with_stars(good, good, 2, "nope", [])
    with pytest.raises(ValueError, match="out of range"):
        replace_run_tokens_with_stars(good, good, 2, "segment", [range(1, 3)])


# ----- interpolation ----------------------------------------------------------


def _stamp(start: float, end: float, score: float = -0.5) -> dict:
    return {"start": start, "end": end, "score": score}


def test_interpolation_spreads_run_between_anchors() -> None:
    words = ["intro", "oh", "ah", "oh", "ah", "outro"]
    kept = [_stamp(1.0, 2.0), _stamp(6.0, 7.0, -0.2)]
    out, notes = interpolate_run_words(words, kept, [range(1, 5)], audio_duration_s=10.0)
    assert notes == [], "if a fully anchored run emits an edge-fallback note then broken"
    assert [w["start_s"] for w in out] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    assert [w["end_s"] for w in out] == [2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    assert all(w["interpolated"] is True and w["score"] is None for w in out[1:5])
    assert "interpolated" not in out[0] and out[0]["score"] == -0.5
    assert out[5]["score"] == -0.2
    assert [w["word"] for w in out] == words


def test_interpolation_edge_fallbacks_are_explicit() -> None:
    # Run touches song START: packed before the right anchor at the median
    # kept-word duration (1.0s here), loudly -- NOT stretched from 0.0s.
    out, notes = interpolate_run_words(["oh", "ah", "oh", "ah", "hello"], [_stamp(8.0, 9.0)], [range(4)], 30.0)
    assert len(notes) == 1 and "START" in notes[0] and "packed" in notes[0]
    assert [w["start_s"] for w in out] == [4.0, 5.0, 6.0, 7.0, 8.0]
    # Run touches song END: packed after the left anchor -- NOT stretched to
    # the audio end (that would smear the run across an instrumental outro).
    out, notes = interpolate_run_words(["hello", "oh", "ah", "oh", "ah"], [_stamp(1.0, 2.0)], [range(1, 5)], 30.0)
    assert len(notes) == 1 and "END" in notes[0] and "packed" in notes[0]
    assert [w["start_s"] for w in out] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert out[4]["end_s"] == 6.0


def test_interpolation_edge_windows_clamp_to_audio_bounds() -> None:
    # END-touching window may not pass the audio end...
    out, _notes = interpolate_run_words(["hello", "oh", "ah", "oh", "ah"], [_stamp(1.0, 2.0)], [range(1, 5)], 4.0)
    assert out[4]["end_s"] == 4.0 and [w["start_s"] for w in out[1:]] == [2.0, 2.5, 3.0, 3.5]
    # ...and a START-touching window may not go below 0.0s.
    out, _notes = interpolate_run_words(["oh", "ah", "oh", "ah", "hello"], [_stamp(2.0, 3.0)], [range(4)], 30.0)
    assert [w["start_s"] for w in out] == [0.0, 0.5, 1.0, 1.5, 2.0]


def test_interpolation_fails_fast() -> None:
    with pytest.raises(RuntimeError, match="no anchor on either side"):
        interpolate_run_words(["oh", "ah", "oh", "ah"], [], [range(4)], 10.0)
    with pytest.raises(ValueError, match="counts must add up"):
        interpolate_run_words(["a", "oh", "ah", "oh", "ah"], [_stamp(0.0, 1.0)] * 2, [range(1, 5)], 10.0)
    with pytest.raises(ValueError, match="maximal"):
        interpolate_run_words(["a", "oh", "ah", "oh", "ah", "ah"], [_stamp(0.0, 1.0)], [range(1, 5), range(5, 6)], 10.0)
