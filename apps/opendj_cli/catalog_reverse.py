"""Deck REV reverse playback verb (issue #9760), registered beside manual loop.

Kept out of ``catalog.py`` so this small verb addition does not pull the whole opendj
import graph into pre-PR affected pytest (pattern: ``catalog_manual_loop.py``).
"""

from __future__ import annotations

from apps.opendj_cli import catalog
from apps.opendj_cli.catalog import Observe, Verb
from apps.opendj_cli.kinds import arg, bool_value, deck_value

_DECK = arg("deck", "deck", deck_value, "1-4")
_ENABLED = arg("enabled", "bool", bool_value, "true|false")

_REVERSE_VERBS: tuple[Verb, ...] = (
    Verb(
        "reverse",
        "reverse",
        (_DECK, _ENABLED),
        note=(
            "DECKUX-16907: rekordbox REV, the deck plays backwards at its tempo; off resumes forward "
            "(at the SLIP position when SLIP is on). Refused on the Rust engine, on stem playback and inside a loop."
        ),
        observes=(Observe(("decks", "{deck}", "reverse"), "enabled"),),
    ),
)


def apply_reverse_verbs() -> None:
    for verb in _REVERSE_VERBS:
        catalog.VERBS[verb.name] = verb
    catalog.VERB_NAMES = catalog.VERB_NAMES + tuple(verb.name for verb in _REVERSE_VERBS)
