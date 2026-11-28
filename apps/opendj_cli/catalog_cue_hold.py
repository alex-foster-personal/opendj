"""CUE hold-to-preview verb registered after the main catalog table (issue #9964, DECKUX-16904).

Kept out of ``catalog.py`` so small verb additions do not pull the whole opendj
import graph into pre-PR affected pytest (same split as ``catalog_manual_loop``).
"""

from __future__ import annotations

from apps.opendj_cli import catalog
from apps.opendj_cli.catalog import Verb
from apps.opendj_cli.kinds import arg, bool_value, deck_value

_CUE_HOLD_VERBS: tuple[Verb, ...] = (
    Verb(
        "cue_hold",
        "cue_hold",
        (arg("deck", "deck", deck_value, "1-4"), arg("held", "bool", bool_value, "true|false")),
        note="DECKUX-16904: true on a paused deck plays from the cue point; false returns to the cue and pauses. Refused on a playing or empty deck.",
    ),
)


def apply_cue_hold_verbs() -> None:
    for verb in _CUE_HOLD_VERBS:
        catalog.VERBS[verb.name] = verb
    catalog.VERB_NAMES = catalog.VERB_NAMES + tuple(verb.name for verb in _CUE_HOLD_VERBS)
