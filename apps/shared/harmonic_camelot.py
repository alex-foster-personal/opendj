"""Camelot wheel for :mod:`apps.shared.harmonic`: key parsing and distance, and the Camelot move rules.

Split out of :mod:`apps.shared.harmonic`, which stays the public entry point and re-exports every
name here, so callers import from it unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Camelot Key
# ---------------------------------------------------------------------------

# Standard notation -> Camelot mapping (from field_mapping_rekordbox_djay.md)
_KEY_TO_CAMELOT: dict[str, tuple[int, str]] = {
    # Minor keys (A suffix)
    "Abm": (1, "A"),
    "G#m": (1, "A"),
    "Ebm": (2, "A"),
    "D#m": (2, "A"),
    "Bbm": (3, "A"),
    "A#m": (3, "A"),
    "Fm": (4, "A"),
    "Cm": (5, "A"),
    "Gm": (6, "A"),
    "Dm": (7, "A"),
    "Am": (8, "A"),
    "Em": (9, "A"),
    "Bm": (10, "A"),
    "F#m": (11, "A"),
    "Gbm": (11, "A"),
    "Dbm": (12, "A"),
    "C#m": (12, "A"),
    # Major keys (B suffix)
    "B": (1, "B"),
    "Gb": (2, "B"),
    "F#": (2, "B"),
    "Db": (3, "B"),
    "C#": (3, "B"),
    "Ab": (4, "B"),
    "G#": (4, "B"),
    "Eb": (5, "B"),
    "D#": (5, "B"),
    "Bb": (6, "B"),
    "A#": (6, "B"),
    "F": (7, "B"),
    "C": (8, "B"),
    "G": (9, "B"),
    "D": (10, "B"),
    "A": (11, "B"),
    "E": (12, "B"),
}


@dataclass(frozen=True, slots=True)
class CamelotKey:
    """Represents a position on the Camelot wheel (1-12, A or B)."""

    number: int  # 1-12
    letter: str  # "A" (minor) or "B" (major)

    def __post_init__(self) -> None:
        if not (1 <= self.number <= 12):
            raise ValueError(f"Camelot number must be 1-12, got {self.number}")
        if self.letter not in ("A", "B"):
            raise ValueError(f"Camelot letter must be 'A' or 'B', got {self.letter!r}")

    def __str__(self) -> str:
        return f"{self.number}{self.letter}"

    @classmethod
    def from_string(cls, s: str) -> CamelotKey:
        """Parse Camelot notation like '8A', '12B'."""
        s = s.strip()
        if not s:
            raise ValueError("Empty Camelot key string")
        letter = s[-1].upper()
        if letter not in ("A", "B"):
            raise ValueError(f"Invalid Camelot key: {s!r}")
        try:
            number = int(s[:-1])
        except ValueError as error:
            raise ValueError(f"Invalid Camelot key: {s!r}") from error
        return cls(number=number, letter=letter)


def shift_camelot(key: str, semitones: int) -> str:
    """The Camelot key heard after a key shift of ``semitones`` (mode kept): one semitone is 7 steps round the wheel.

    Mirrors the webui's ``effectiveCamelotKey``: 9A shifted +1 is 4A (E minor up to F minor).
    """
    parsed = CamelotKey.from_string(key)
    if semitones == 0:
        return str(parsed)
    return str(CamelotKey(number=(parsed.number - 1 + 7 * semitones) % 12 + 1, letter=parsed.letter))


def key_to_camelot(key_string: str) -> CamelotKey:
    """Convert standard notation (Am, C, F#m, Bb) to CamelotKey.

    Also accepts Camelot notation (8A, 12B) directly.
    """
    if not key_string or not key_string.strip():
        raise ValueError("Empty key string")

    key_string = key_string.strip()

    # Try Camelot notation first (e.g. "8A", "12B")
    if key_string[-1] in ("A", "B") and key_string[:-1].isdigit():
        return CamelotKey.from_string(key_string)

    # Standard notation lookup
    if key_string in _KEY_TO_CAMELOT:
        number, letter = _KEY_TO_CAMELOT[key_string]
        return CamelotKey(number=number, letter=letter)

    raise ValueError(f"Unknown key: {key_string!r}")


def _camelot_distance(k1: CamelotKey, k2: CamelotKey) -> int:
    """Circular distance on the Camelot wheel (0-6)."""
    diff = abs(k1.number - k2.number)
    return min(diff, 12 - diff)


def camelot_distance(k1: CamelotKey, k2: CamelotKey) -> int:
    """Public circular distance on the Camelot wheel (0-6).

    Stable public wrapper over the internal implementation so callers
    outside this module do not depend on a private symbol.
    """
    return _camelot_distance(k1, k2)


# ---------------------------------------------------------------------------
# Camelot mixing rules (the compatible filter's checkboxes)
# ---------------------------------------------------------------------------
# ONE rule list for the server (ui-prefs validation, this module) and the
# browser (player/key/camelot-rules.generated.ts, written from this table by
# scripts/gen_camelot_rules_ts.py; tests/shared/test_camelot_rules.py fails
# when the two differ). Each rule is a set of moves FROM the reference key TO
# a candidate. A move names which reference letter it applies to ("*" = both),
# whether the candidate keeps the letter ("same") or switches it ("other"),
# and the signed Camelot-number step, wrapping 12 <-> 1. Every rule respects
# the A/B letter: no rule matches by number alone.
#
# Definitions follow Mixed In Key, "Use Advanced Harmonic Mixing Techniques"
# (https://mixedinkey.com/Book/Use-Advanced-Harmonic-Mixing-Techniques/) and
# DJ.Studio, "How To DJ using compatible Keys"
# (https://dj.studio/blog/compatible-keys):
# - diagonal: Mixed In Key's diagonal move, B to A one number UP (8B -> 9A)
#   and A to B one number DOWN (8A -> 7B).
# - energy boost / drop: two numbers up / down on the same letter (8A -> 10A
#   / 6A), DJ.Studio's "Energy Boost +2".
# - Jaws: Mixed In Key's -5 move (8A -> 3A), which is the same wheel position
#   as DJ.Studio's +7 (each wheel step is a fifth, so it is one semitone up).
# - pay attention: Mixed In Key's -3 move (8A -> 5A, the same position as +9).
#   Usable but mood-changing, so it is off by default.
#
# Every rule also carries a SCORE and each move a DIRECTION (lift, drop or
# neutral), the scoring table of
# private-path-redacted
# section 3. Scores are Mixed In Key-mimicked priors kept as data (a later
# calibration refits them against the maintainer's blind picks); the row order is the
# claim. The rules are DIRECTIONAL: 5B -> 6A is the good diagonal (0.75) while
# 8B -> 7A, the same wheel distance the other way round, is the wrong-way
# diagonal MIK says fails (0.30). The rows after pay_attention are scoring
# relations, not MIK-named moves; they are off by default in the filter.


@dataclass(frozen=True, slots=True)
class CamelotMove:
    """One reference -> candidate move on the wheel."""

    from_letter: str  # "A", "B" or "*" (either)
    to_letter: str  # "same" or "other"
    step: int  # signed Camelot-number step, applied mod 12
    direction: str  # "lift", "drop" or "neutral": what the move does to the energy
    interval: str  # the tonic interval heard, for reasons ("fifth up")


@dataclass(frozen=True, slots=True)
class CamelotRule:
    id: str
    label: str
    example: str
    default_on: bool
    score: float  # smoothness prior, 0..1 (spec 07 section 3)
    moves: tuple[CamelotMove, ...]


LIFT = "lift"
DROP = "drop"
NEUTRAL = "neutral"
KEY_MOVES: tuple[str, ...] = (LIFT, DROP, NEUTRAL)

#: The relation and score of a pair no rule covers.
CLASH_RELATION = "clash"
CLASH_SCORE = 0.10

#: Relations that read as a key clash on long blends (16+ bars in ``propose._style_fit``).
LONG_BLEND_KEY_CLASH_RELATIONS: frozenset[str] = frozenset(
    {CLASH_RELATION, "tritone", "semitone_down", "wrong_way_diagonal"}
)

CAMELOT_RULES: tuple[CamelotRule, ...] = (
    CamelotRule(
        "same_key", "Same key", "8A \u2192 8A", True, 1.00, (CamelotMove("*", "same", 0, NEUTRAL, "same key"),)
    ),
    CamelotRule(
        "adjacent",
        "\u00b11 same letter",
        "8A \u2192 7A / 9A",
        True,
        0.90,
        (CamelotMove("*", "same", 1, LIFT, "fifth up"), CamelotMove("*", "same", -1, NEUTRAL, "fourth up")),
    ),
    CamelotRule(
        "relative",
        "Relative (A/B)",
        "8A \u2192 8B, 8B \u2192 8A",
        True,
        0.95,
        (CamelotMove("*", "other", 0, NEUTRAL, "relative major/minor"),),
    ),
    CamelotRule(
        "diagonal",
        "Diagonal",
        "8B \u2192 9A, 8A \u2192 7B",
        False,
        0.75,
        (
            CamelotMove("B", "other", 1, NEUTRAL, "mediant, I to iii"),
            CamelotMove("A", "other", -1, NEUTRAL, "submediant, i to VI"),
        ),
    ),
    CamelotRule(
        "energy_boost",
        "Energy boost +2",
        "8A \u2192 10A",
        False,
        0.55,
        (CamelotMove("*", "same", 2, LIFT, "whole tone up"),),
    ),
    CamelotRule(
        "energy_drop",
        "Energy drop \u22122",
        "8A \u2192 6A",
        False,
        0.50,
        (CamelotMove("*", "same", -2, DROP, "whole tone down"),),
    ),
    CamelotRule(
        "jaws", "Jaws \u22125 (= +7)", "8A \u2192 3A", False, 0.30, (CamelotMove("*", "same", -5, LIFT, "semitone up"),)
    ),
    CamelotRule(
        "pay_attention",
        "Pay attention \u22123",
        "8A \u2192 5A",
        False,
        0.45,
        (CamelotMove("*", "same", -3, NEUTRAL, "minor third up"),),
    ),
    CamelotRule(
        "wrong_way_diagonal",
        "Wrong-way diagonal",
        "8B \u2192 7A, 8A \u2192 9B",
        False,
        0.30,
        (
            CamelotMove("B", "other", -1, NEUTRAL, "whole tone up, no shared triad tone"),
            CamelotMove("A", "other", 1, NEUTRAL, "whole tone down, no shared triad tone"),
        ),
    ),
    CamelotRule(
        "parallel",
        "Parallel (same tonic)",
        "8B \u2192 5A, 5A \u2192 8B",
        False,
        0.40,
        (
            CamelotMove("B", "other", -3, NEUTRAL, "same tonic, major to minor"),
            CamelotMove("A", "other", 3, NEUTRAL, "same tonic, minor to major"),
        ),
    ),
    CamelotRule(
        "minor_third_down",
        "Minor third down +3",
        "8A \u2192 11A",
        False,
        0.35,
        (CamelotMove("*", "same", 3, NEUTRAL, "minor third down"),),
    ),
    CamelotRule(
        "major_third",
        "Major third +4",
        "10B \u2192 2B",
        False,
        0.35,
        (CamelotMove("*", "same", 4, LIFT, "major third up"),),
    ),
    CamelotRule(
        "semitone_down",
        "Semitone down +5",
        "8A \u2192 1A",
        False,
        0.15,
        (CamelotMove("*", "same", 5, NEUTRAL, "semitone down"),),
    ),
    CamelotRule(
        "tritone", "Tritone +6", "8A \u2192 2A", False, 0.05, (CamelotMove("*", "same", 6, NEUTRAL, "tritone"),)
    ),
)

CAMELOT_RULE_IDS: tuple[str, ...] = tuple(rule.id for rule in CAMELOT_RULES)
DEFAULT_CAMELOT_RULE_IDS: tuple[str, ...] = tuple(rule.id for rule in CAMELOT_RULES if rule.default_on)
_CAMELOT_RULES_BY_ID: dict[str, CamelotRule] = {rule.id: rule for rule in CAMELOT_RULES}


def _move_matches(move: CamelotMove, reference: CamelotKey, candidate: CamelotKey) -> bool:
    if move.from_letter not in ("*", reference.letter):
        return False
    same_letter = candidate.letter == reference.letter
    if same_letter != (move.to_letter == "same"):
        return False
    return (reference.number - 1 + move.step) % 12 == candidate.number - 1


def camelot_rule_matches(rule_id: str, reference: str, candidate: str) -> bool:
    """True when ``candidate`` is ``rule_id``'s move away from ``reference``.

    Raises ValueError for an unknown rule id or an unparseable key: a filter
    that silently treated either as "no match" would hide the bad input.
    """
    rule = _CAMELOT_RULES_BY_ID.get(rule_id)
    if rule is None:
        raise ValueError(f"unknown Camelot rule {rule_id!r}; known: {', '.join(CAMELOT_RULE_IDS)}")
    ref = key_to_camelot(reference)
    cand = key_to_camelot(candidate)
    return any(_move_matches(move, ref, cand) for move in rule.moves)


def camelot_rules_allow(reference: str, candidate: str, rule_ids: tuple[str, ...] | list[str]) -> bool:
    """True when any enabled rule takes ``reference`` to ``candidate``.

    Every rule id is checked before any is tried, so an unknown one always raises.
    """
    unknown = [rule_id for rule_id in rule_ids if rule_id not in _CAMELOT_RULES_BY_ID]
    if unknown:
        raise ValueError(f"unknown Camelot rule {unknown[0]!r}; known: {', '.join(CAMELOT_RULE_IDS)}")
    return any(camelot_rule_matches(rule_id, reference, candidate) for rule_id in rule_ids)
