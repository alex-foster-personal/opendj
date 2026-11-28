"""requirement: SKIN-14260 (issue #14172, PLAN.md 4.1)

[if] a skin id or picker name has a DJ software mark outside the allowlist [then] the scan fails, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.skins.neutral_names import find_mark_uses, parse_ui_skin_ts

pytestmark = pytest.mark.requirement("SKIN-14260")

ROOT = Path(__file__).resolve().parents[2]
UI_SKIN_TS = ROOT / "apps/webui/frontend/src/lib/rb/ui-skin.ts"

# Baseline: shipped on main before this check existed. Do not add to this list; rename instead.
ALLOWLIST: set[tuple[str, str]] = {
    ("practice-traktor-s4-mk3", "id"),  # hardware practice skin id names the controller line
}


def test_find_mark_uses_word_match() -> None:
    assert find_mark_uses("Rekordbox") == ["rekordbox"]
    assert find_mark_uses("practice-traktor-s4") == ["traktor"]
    assert find_mark_uses("Engine-DJ look") == ["engine dj"]
    assert find_mark_uses("Booth Classic") == []
    assert find_mark_uses("djayish") == []


def test_skin_json_ids_and_names_are_neutral() -> None:
    manifests = sorted((ROOT / "data/skins").glob("*/skin.json"))
    assert manifests
    bad = []
    for path in manifests:
        data = json.loads(path.read_text())
        skin = data.get("id", path.parent.name)
        for field in ("id", "display_name"):
            for mark in find_mark_uses(str(data.get(field, ""))):
                if (skin, field) not in ALLOWLIST:
                    bad.append(f"{path.relative_to(ROOT)} {field}: {mark}")
    assert not bad, "trademark in skin id/name: " + "; ".join(bad)


def test_description_mark_passes() -> None:
    data = {"id": "booth-classic", "display_name": "Booth Classic", "inspired_by_note": "rekordbox-style"}
    assert not find_mark_uses(data["id"]) and not find_mark_uses(data["display_name"])


def test_ui_skin_ts_choices_and_labels_are_neutral() -> None:
    choices, labels = parse_ui_skin_ts(UI_SKIN_TS.read_text())
    bad = [f"choice {c}: {m}" for c in choices for m in find_mark_uses(c)]
    bad += [f"label {k}: {m}" for k, v in labels.items() for m in find_mark_uses(v)]
    assert not bad, "trademark in ui-skin.ts: " + "; ".join(bad)


def test_ui_skin_ts_fixture_mark_is_found() -> None:
    src = (
        "export const UI_SKIN_CHOICES: readonly UiSkin[] = ['serato'];\n"
        "export const UI_SKIN_LABELS: Readonly<Record<UiSkin, string>> = {\n\tserato: 'Serato'\n};\n"
    )
    choices, labels = parse_ui_skin_ts(src)
    assert find_mark_uses(choices[0]) == ["serato"] and find_mark_uses(labels["serato"]) == ["serato"]


def test_ui_skin_ts_without_labels_block_fails() -> None:
    with pytest.raises(ValueError):
        parse_ui_skin_ts("export const UI_SKIN_CHOICES = ['default'];\n")
