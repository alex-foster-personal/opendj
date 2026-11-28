"""Pure harmony gate over key tiers: untrusted, weak ``harmony_low``, uncertainty (#15518).

Single-line intent:
  - [if] untrusted out does not leave harmony unscored with its reason [then] fail, [else stop].
  - [if] weak in 8A/8B against trusted out 8A does not set harmony_low to min compat [then] fail, [else stop].
  - [if] harmony minus harmony_low exceeds 0.3 but reasons omit key uncertain 8A or 8B [then] fail, [else stop].
  - [if] both trusted sides still expose harmony_low or extra reasons [then] fail, [else stop].
"""

from __future__ import annotations

import pytest

from apps.autodj.harmony_gate import gate_harmony
from apps.autodj.key_tiers import KeyHypothesis, KeyTierResult, key_tier
from apps.shared.harmonic import key_compat

pytestmark = pytest.mark.requirement("AUTODJ-16381")


def test_untrusted_out_leaves_harmony_unscored_with_reason() -> None:
    """[if] out is untrusted MIK 0.55 [then] score is None and its reason is listed, [else stop]."""
    out = key_tier({"mik": "8A"}, mik_confidence=0.55)
    in_ = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    result = gate_harmony(out, in_, harmony=0.9)
    assert result.score is None
    assert result.harmony_low is None
    assert out.reason in result.reasons
    assert result.score != 0.5


def test_weak_in_exposes_harmony_low() -> None:
    """[if] weak in has 8A and 8B against trusted out 8A [then] harmony_low is the min compat, [else stop]."""
    out = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    in_ = KeyTierResult(
        "weak",
        (KeyHypothesis("8A", 1.0, "mik"), KeyHypothesis("8B", 0.3, "mik")),
        "MIK 0.80, no corroboration",
    )
    expected = min(key_compat("8A", "8A").score, key_compat("8A", "8B").score)
    result = gate_harmony(out, in_, harmony=1.0)
    assert result.score == 1.0
    assert result.harmony_low == pytest.approx(expected)


def test_large_gap_adds_key_uncertain_reason() -> None:
    """[if] harmony minus harmony_low exceeds 0.3 [then] reasons name 8A or 8B, [else stop]."""
    out = KeyTierResult("trusted", (KeyHypothesis("10A", 1.0, "mik"),), "MIK 0.95")
    in_ = KeyTierResult(
        "weak",
        (KeyHypothesis("8A", 1.0, "mik"), KeyHypothesis("8B", 0.3, "mik")),
        "MIK 0.80, no corroboration",
    )
    low = min(key_compat("10A", "8A").score, key_compat("10A", "8B").score)
    assert 0.55 - low > 0.3
    result = gate_harmony(out, in_, harmony=0.55)
    assert "key uncertain: 8A or 8B" in result.reasons


def test_both_trusted_passes_headline_without_harmony_low() -> None:
    """[if] both sides are trusted [then] harmony_low is None and reasons empty, [else stop]."""
    out = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    in_ = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    result = gate_harmony(out, in_, harmony=0.9)
    assert result.score == 0.9
    assert result.harmony_low is None
    assert result.reasons == ()


def test_untrusted_in_mirrors_out_unscored() -> None:
    """[if] in is untrusted [then] score is None with in reason only, [else stop]."""
    out = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    in_ = key_tier({"mik": "8A"}, mik_confidence=0.55)
    result = gate_harmony(out, in_, harmony=0.9)
    assert result.score is None
    assert in_.reason in result.reasons


def test_hypothesis_below_weight_floor_ignored_for_low() -> None:
    """[if] a third hypothesis is below 0.2 weight [then] it does not lower harmony_low, [else stop]."""
    out = KeyTierResult("trusted", (KeyHypothesis("8A", 1.0, "mik"),), "MIK 0.95")
    in_ = KeyTierResult(
        "weak",
        (
            KeyHypothesis("8A", 1.0, "mik"),
            KeyHypothesis("8B", 0.3, "mik"),
            KeyHypothesis("3B", 0.19, "mik"),
        ),
        "MIK 0.80, no corroboration",
    )
    without_extra = min(key_compat("8A", "8A").score, key_compat("8A", "8B").score)
    with_extra = min(
        key_compat("8A", "8A").score,
        key_compat("8A", "8B").score,
        key_compat("8A", "3B").score,
    )
    assert with_extra < without_extra
    result = gate_harmony(out, in_, harmony=1.0)
    assert result.harmony_low == pytest.approx(without_extra)
