"""Taste variant selection for calibration manifests (pure functions)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from apps.transition_score.contract import CORE_FACTORS
from apps.transition_score.contract import Candidate, TryResult

from scripts.bench.tryer_calibration.build_manifest_config import CFG


# -----------------------------------------------------------------------------
# selection (pure)
# -----------------------------------------------------------------------------
SELECTION_RULE = (
    "taste-v3: factorial (family A, exit X), (family B, exit X), (family A, exit Y) in plan_sha256 order, core lanes "
    "preferred; else taste-v1 walk with the reason recorded; M and vetoes ignored for selection and recorded; "
    "anchor = first variant with incoming +40 ms; played clip = plan span + 2 bars each side; plus the first "
    "lull_then_drop candidate in plan_sha256 order as role lull when the pair renders one (D13)"
)


#: Style families: the taste choice is the KIND of move, not its exact preset.
STYLE_FAMILY: dict[str, str] = {
    "bass_swap_blend": "blend",
    "long_blend": "blend",
    "melt": "blend",
    "wave": "blend",
    "crossfade": "crossfade",
    "filter_sweep": "filter",
    "rise": "filter",
    "cut": "cut",
    "drop_swap": "cut",
    "echo_out": "fx",
    "noise_build": "fx",
    "stem_swap": "stem",
    "loop_extend": "loop",
    # D13: its own family, outside the core lanes, so it never enters the taste factorial; added as role "lull".
    "lull_then_drop": "lull",
    # Overlap and three-band blends share the blend family; dissolve fades the incoming in under the outgoing.
    "bass_phrase_swap": "blend",
    "three_band_fade": "blend",
    "dissolve": "blend",
    # Cut-in / center-cut lanes and the aligned double drop share the cut family with cut and drop_swap.
    "cut_in_fade_out": "cut",
    "center_cut": "cut",
    "double_drop": "cut",
    # Stem moves share the stem family with stem_swap.
    "drum_hold": "stem",
    "bass_stem": "stem",
    "acapella_over": "stem",
}


def cue_bars(candidate: Candidate) -> tuple[int, int]:
    """(outgoing, incoming) window start bars from the plan; KeyError names the gap."""
    return (int(candidate.plan["out"]["window"]["start_bar"]), int(candidate.plan["in"]["window"]["start_bar"]))


def family_of(candidate: Candidate) -> str:
    if candidate.style not in STYLE_FAMILY:
        raise KeyError(f"style {candidate.style!r} has no family in STYLE_FAMILY")
    return STYLE_FAMILY[candidate.style]


def exit_bar(candidate: Candidate) -> int:
    """The outgoing bar the transition ends on: its cue placement on the outgoing track."""
    return cue_bars(candidate)[0] + candidate.bars


@dataclass(frozen=True)
class Selection:
    variants: list[Candidate]
    design: str  # "factorial" or "fallback"
    reason: str | None


def _factorial(candidates: tuple[Candidate, ...], lanes: tuple[str, ...] | None) -> list[Candidate] | None:
    def allowed(c: Candidate) -> bool:
        return lanes is None or family_of(c) in lanes

    for a in candidates:
        if not allowed(a):
            continue
        for b in candidates:
            if not allowed(b) or family_of(b) == family_of(a) or exit_bar(b) != exit_bar(a):
                continue
            for c in candidates:
                if family_of(c) == family_of(a) and exit_bar(c) != exit_bar(a):
                    return [a, b, c]
    return None


def _taste_v1_walk(candidates: tuple[Candidate, ...], count: int) -> list[Candidate]:
    chosen = [candidates[0]]
    for candidate in candidates[1:]:
        if len(chosen) < count and family_of(candidate) not in {family_of(c) for c in chosen}:
            chosen.append(candidate)
    for candidate in candidates[1:]:
        seen = {(family_of(c), exit_bar(c)) for c in chosen}
        if len(chosen) < count and candidate not in chosen and (family_of(candidate), exit_bar(candidate)) not in seen:
            chosen.append(candidate)
    return chosen


def _no_factorial_reason(candidates: tuple[Candidate, ...]) -> str:
    """Why no (A,X),(B,X),(A,Y) triple exists among these candidates."""
    families = {family_of(c) for c in candidates}
    families_at_exit: dict[int, set[str]] = {}
    for c in candidates:
        families_at_exit.setdefault(exit_bar(c), set()).add(family_of(c))
    if len(families) < 2:
        return f"only one style family ({sorted(families)[0]}) among {len(candidates)} candidates"
    if not any(len(f) > 1 for f in families_at_exit.values()):
        return "no exit bar is shared by two families"
    return "no family offers a second exit bar"


def select_taste_variants(result: TryResult, *, count: int = 3) -> Selection | str:
    """taste-v3: a family x exit-bar factorial where the candidates allow it, else the v1 walk with a reason.

    Candidates are taken in plan_sha256 order, a property of the plan alone: the try-er's own order (and its
    c1..cN ids) follow M, so a scorer change would otherwise change the clips the taste experiment hears.
    """
    rendered = tuple(
        sorted((c for c in result.candidates if c.refused is None), key=lambda c: c.plan_sha256)
    )  # a refused candidate has no audio to rate
    if not rendered:
        return f"try_pair returned no rendered candidates ({len(result.candidates)} refused)"
    # D13: lulls are role "lull", never a taste variant (factorial, any-family retry, or v1 walk).
    taste = tuple(c for c in rendered if c.style != "lull_then_drop")
    if not taste:
        return f"no taste contrast: all {len(rendered)} rendered candidates share family and exit bar"
    for lanes in (CFG.CORE_LANES, None):
        triple = _factorial(taste, lanes)
        if triple is not None:
            return Selection(
                triple, "factorial", None if lanes else "no factorial within the core lanes; used any family"
            )
    reason = _no_factorial_reason(taste)
    chosen = _taste_v1_walk(taste, count)
    if len(chosen) < 2:
        return f"no taste contrast: all {len(rendered)} rendered candidates share family and exit bar"
    return Selection(chosen, "fallback", reason)


def lull_candidate(result: TryResult, chosen: list[Candidate]) -> Candidate | None:
    """D13: the first rendered lull_then_drop candidate in plan_sha256 order not already chosen, so the maintainer can hear the
    intended lull-then-smash shape beside the taste variants; None when the pair renders none."""
    lulls = sorted(
        (c for c in result.candidates if c.refused is None and c.style == "lull_then_drop" and c not in chosen),
        key=lambda c: c.plan_sha256,
    )
    return lulls[0] if lulls else None


def layer2_features(candidate: Candidate) -> dict[str, float]:
    """Taste features only: style, overlap length, cue placement, layer-2 factors."""
    out_cue, in_cue = cue_bars(candidate)
    features: dict[str, float] = {
        f"family:{family_of(candidate)}": 1.0,
        "overlap_bars_log2": math.log2(candidate.bars),
        "exit_bar_phrases": exit_bar(candidate) / CFG.PHRASE_BARS,
        "out_cue_on_phrase": float((out_cue - 1) % CFG.PHRASE_BARS == 0),
        "in_cue_on_phrase": float((in_cue - 1) % CFG.PHRASE_BARS == 0),
    }
    for name in CFG.LAYER2_FACTORS:
        if name in candidate.factors:
            features[name] = float(candidate.factors[name])
    leaked = set(features) & set(CORE_FACTORS)
    if leaked:
        raise AssertionError(f"hygiene factors leaked into taste features: {sorted(leaked)}")
    return features


def style_vocabulary(features: list[dict[str, float]]) -> list[dict[str, float]]:
    """Give every candidate every family column (0.0 where it is another family)."""
    styles = sorted({k for f in features for k in f if k.startswith("family:")})
    return [{**{s: 0.0 for s in styles}, **f} for f in features]
