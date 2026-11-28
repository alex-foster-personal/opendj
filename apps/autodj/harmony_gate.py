"""Pure harmony gate over key confidence tiers (#15518, parent #10139).

Applies tier policy to a caller-supplied headline compatibility: untrusted keys leave
harmony unscored, weak keys expose worst-case ``harmony_low``, and a large gap adds an
uncertainty reason. Not wired into scoring yet.
"""

from __future__ import annotations

from dataclasses import dataclass

from apps.autodj.key_tiers import KeyHypothesis, KeyTierResult
from apps.shared.harmonic import key_compat

HYPOTHESIS_WEIGHT_FLOOR = 0.2
UNCERTAINTY_GAP = 0.3


@dataclass(frozen=True)
class HarmonyGate:
    score: float | None
    harmony_low: float | None
    reasons: tuple[str, ...]


def _eligible_hypotheses(side: KeyTierResult) -> tuple[KeyHypothesis, ...]:
    return tuple(h for h in side.hypotheses if h.weight >= HYPOTHESIS_WEIGHT_FLOOR)


def _harmony_low(out: KeyTierResult, in_: KeyTierResult) -> float | None:
    if out.tier == "trusted" and in_.tier == "trusted":
        return None
    out_h = _eligible_hypotheses(out)
    in_h = _eligible_hypotheses(in_)
    if not out_h or not in_h:
        return None
    return min(key_compat(oh.key, ih.key).score for oh in out_h for ih in in_h)


def _uncertainty_side(out: KeyTierResult, in_: KeyTierResult) -> KeyTierResult | None:
    in_elig = _eligible_hypotheses(in_)
    out_elig = _eligible_hypotheses(out)
    if in_.tier == "weak" and len(in_elig) >= 2:
        return in_
    if out.tier == "weak" and len(out_elig) >= 2:
        return out
    return None


def _uncertainty_keys(side: KeyTierResult) -> tuple[str, str] | None:
    eligible = _eligible_hypotheses(side)
    if len(eligible) < 2:
        return None
    ranked = sorted(enumerate(eligible), key=lambda item: (-item[1].weight, item[0]))
    return ranked[0][1].key, ranked[1][1].key


def gate_harmony(out: KeyTierResult, in_: KeyTierResult, harmony: float) -> HarmonyGate:
    """Apply tier policy to headline ``harmony`` between outgoing ``out`` and incoming ``in_``."""
    reasons: list[str] = []
    if out.tier == "untrusted":
        reasons.append(out.reason)
    if in_.tier == "untrusted":
        reasons.append(in_.reason)
    if reasons:
        return HarmonyGate(score=None, harmony_low=None, reasons=tuple(reasons))

    low = _harmony_low(out, in_)
    if low is not None and harmony - low > UNCERTAINTY_GAP:
        weak_side = _uncertainty_side(out, in_)
        if weak_side is not None:
            pair = _uncertainty_keys(weak_side)
            if pair is not None:
                lead, runner = pair
                reasons.append(f"key uncertain: {lead} or {runner}")

    return HarmonyGate(score=harmony, harmony_low=low, reasons=tuple(reasons))
