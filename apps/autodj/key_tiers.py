"""Key confidence tier from MIK, rekordbox and the own key lane (#10139), pure.

Harmony must never be scored with confidence on a guessed key. Each track's key
gets a tier and a weighted hypothesis set, per the confidence gating in
`private-path-redacted`
section 3 (bands mimic `apps/mik/cli.py`: 0.70 floor, 0.90 trusted):

- trusted: two or more sources agree exactly, or MIK >= 0.90 alone;
- weak: a single source, MIK 0.70 to 0.90, own margin 0.005 to 0.01, or sources
  that differ only by a relative or fifth; the relative (or the other source's
  key) is kept as a runner-up at weight 0.3;
- untrusted: MIK < 0.70 uncorroborated, no tonal center, or sources disagreeing
  beyond a relative or fifth.

Scoring does not read this yet; it only gets the types to adopt later.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from apps.shared.harmonic import CamelotKey, key_compat, key_to_camelot

KeySource = Literal["mik", "rekordbox", "own"]
KeyTier = Literal["trusted", "weak", "untrusted"]

KEY_SOURCES: tuple[KeySource, ...] = ("mik", "rekordbox", "own")
MIK_TRUSTED = 0.90
MIK_FLOOR = 0.70
OWN_MARGIN_WEAK = 0.01
OWN_MARGIN_FLOOR = 0.005
RUNNER_UP_WEIGHT = 0.3
# Relations a second key may have to the first and still count as near agreement.
_NEAR_RELATIONS = frozenset({"same_key", "relative", "adjacent"})


@dataclass(frozen=True)
class KeyHypothesis:
    key: str
    weight: float
    source: KeySource


@dataclass(frozen=True)
class KeyTierResult:
    tier: KeyTier
    hypotheses: tuple[KeyHypothesis, ...]
    reason: str


def _relative(key: str) -> str:
    parsed = key_to_camelot(key)
    return str(CamelotKey(parsed.number, "B" if parsed.letter == "A" else "A"))


def _untrusted(reason: str) -> KeyTierResult:
    return KeyTierResult("untrusted", (), f"key untrusted: {reason}")


def _with_relative(key: str, source: KeySource) -> tuple[KeyHypothesis, ...]:
    return (KeyHypothesis(key, 1.0, source), KeyHypothesis(_relative(key), RUNNER_UP_WEIGHT, source))


def _single(source: KeySource, key: str, mik_confidence: float | None, own_margin: float | None) -> KeyTierResult:
    if source == "mik":
        if mik_confidence is None:
            return KeyTierResult("weak", (KeyHypothesis(key, 1.0, source),), "single source: MIK, no confidence")
        if mik_confidence >= MIK_TRUSTED:
            return KeyTierResult("trusted", (KeyHypothesis(key, 1.0, source),), f"MIK {mik_confidence:.2f}")
        if mik_confidence >= MIK_FLOOR:
            return KeyTierResult("weak", _with_relative(key, source), f"MIK {mik_confidence:.2f}, no corroboration")
        return _untrusted(f"MIK {mik_confidence:.2f}, no corroboration")
    if source == "own" and own_margin is not None and own_margin < OWN_MARGIN_WEAK:
        if own_margin < OWN_MARGIN_FLOOR:
            return _untrusted(f"own margin {own_margin:.3f}, no corroboration")
        return KeyTierResult("weak", _with_relative(key, source), f"own margin {own_margin:.3f}")
    return KeyTierResult("weak", (KeyHypothesis(key, 1.0, source),), f"single source: {source}")


def key_tier(
    sources: Mapping[str, str],
    *,
    mik_confidence: float | None = None,
    own_margin: float | None = None,
    no_tonal_center: bool = False,
) -> KeyTierResult:
    """The tier and hypotheses for one track's key, from each source's key (Camelot or standard)."""
    unknown = sorted(set(sources) - set(KEY_SOURCES))
    if unknown:
        raise ValueError(f"unknown key source(s) {unknown}; known: {list(KEY_SOURCES)}")
    if no_tonal_center:
        return _untrusted("no tonal center")
    present = [(source, str(key_to_camelot(sources[source]))) for source in KEY_SOURCES if sources.get(source)]
    if not present:
        return _untrusted("no key from any source")
    if len(present) == 1:
        source, key = present[0]
        return _single(source, key, mik_confidence, own_margin)
    keys = {key for _, key in present}
    if len(keys) == 1:
        source, key = present[0]
        names = ", ".join(name for name, _ in present)
        return KeyTierResult("trusted", (KeyHypothesis(key, 1.0, source),), f"{names} agree on {key}")
    lead_source, lead = present[0]
    if all(key_compat(lead, key).relation in _NEAR_RELATIONS for _, key in present[1:]):
        runners = {key: source for source, key in present[1:] if key != lead}
        hypotheses = (KeyHypothesis(lead, 1.0, lead_source),) + tuple(
            KeyHypothesis(key, RUNNER_UP_WEIGHT, source) for key, source in runners.items()
        )
        return KeyTierResult("weak", hypotheses, "sources differ by a relative or fifth")
    detail = ", ".join(f"{name} {key}" for name, key in present)
    return _untrusted(f"sources disagree ({detail})")
