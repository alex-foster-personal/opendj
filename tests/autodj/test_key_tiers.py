"""Tests for :mod:`apps.autodj.key_tiers`, the key confidence tier (#10139)."""

from __future__ import annotations

from apps.autodj.key_tiers import KeyHypothesis, key_tier


def test_mik_alone_is_trusted_high_and_untrusted_low() -> None:
    """[if] MIK says 8A at 0.95 alone [then] trusted, and at 0.55 alone untrusted with the MIK reason, [else stop]."""
    assert key_tier({"mik": "8A"}, mik_confidence=0.95).tier == "trusted"
    low = key_tier({"mik": "8A"}, mik_confidence=0.55)
    assert low.tier == "untrusted"
    assert low.reason == "key untrusted: MIK 0.55, no corroboration"


def test_mik_mid_band_is_weak_with_its_relative_runner_up() -> None:
    """[if] MIK says 8A at 0.80 alone [then] the tier is weak with 8A at 1.0 and 8B at 0.3, [else stop]."""
    result = key_tier({"mik": "8A"}, mik_confidence=0.80)
    assert result.tier == "weak"
    assert result.hypotheses == (KeyHypothesis("8A", 1.0, "mik"), KeyHypothesis("8B", 0.3, "mik"))


def test_rekordbox_and_own_disagreeing_far_is_untrusted_agreeing_is_trusted() -> None:
    """[if] rekordbox 8A and own 3B (neither relative nor fifth) [then] untrusted, and both 8A [then] trusted, [else stop]."""
    assert key_tier({"rekordbox": "8A", "own": "3B"}).tier == "untrusted"
    agreed = key_tier({"rekordbox": "8A", "own": "8A"})
    assert agreed.tier == "trusted"
    assert agreed.hypotheses == (KeyHypothesis("8A", 1.0, "rekordbox"),)


def test_no_tonal_center_is_untrusted_whatever_the_sources_say() -> None:
    """[if] the own lane reports no tonal center [then] the tier is untrusted even when sources agree, [else stop]."""
    assert key_tier({"rekordbox": "8A", "own": "8A"}, no_tonal_center=True).tier == "untrusted"
