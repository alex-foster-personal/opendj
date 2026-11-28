"""Shadow deck clock-lock verbs (issue #15198), registered beside manual loop."""

from __future__ import annotations

from apps.opendj_cli import catalog
from apps.opendj_cli.catalog import Verb
from apps.opendj_cli.kinds import arg, deck_value, shadow_deck_value, stem_manifest_part_value, text_value

_SHADOW = arg("shadow_deck", "shadow_deck", shadow_deck_value, "5-8")
_PARENT = arg("parent_deck", "parent_deck", deck_value, "1-4")
_STABLE_ID = arg("stable_id", "text", text_value, "track stable id")
_PART = arg("part", "enum", stem_manifest_part_value, "vocals|instrumental|drums|bass|other")

_SHADOW_VERBS: tuple[Verb, ...] = (
    Verb(
        "shadow_start",
        "shadow_start",
        (_SHADOW, _PARENT, _STABLE_ID, _PART),
        note=(
            "STEMS-16181: clock-lock shadow deck 5-8 to live parent 1-4 on one validated "
            "stem part from the parent track's bundle; missing parts refuse before the engine runs."
        ),
    ),
    Verb(
        "shadow_stop",
        "shadow_stop",
        (_SHADOW,),
        note="STEMS-16181: unload a shadow deck 5-8 and drop its parent clock-lock.",
    ),
)


def apply_shadow_verbs() -> None:
    for verb in _SHADOW_VERBS:
        catalog.VERBS[verb.name] = verb
    catalog.VERB_NAMES = catalog.VERB_NAMES + tuple(verb.name for verb in _SHADOW_VERBS)
