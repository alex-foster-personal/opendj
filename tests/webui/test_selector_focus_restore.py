"""SEARCH-NAV-14786: selector focus survives library filter refresh on /performance.

- [if] focus restore ships on /performance [then] register and panel source guards hold, [else stop].
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.requirement("SEARCH-NAV-14786")

REPO = Path(__file__).resolve().parents[2]
REGISTER = REPO / "apps/webui/frontend/src/lib/keyboard/selector-register.ts"
PANEL = REPO / "apps/webui/frontend/src/lib/components/rb/BrowserPanel.svelte"


def test_active_selector_node_id_excludes_editable_controls() -> None:
    """[if] search input holds focus [then] activeSelectorNodeId skips input, [else stop]."""
    src = REGISTER.read_text(encoding="utf-8")
    assert "_isEditableNonSelectorControl(active)" in src
    assert "input, textarea, select" in src
    assert "contenteditable" in src


def test_restore_skips_only_editable_non_selector_focus() -> None:
    """[if] editable control has focus [then] restoreSelectorFocusAfterRefresh returns null, [else stop]."""
    src = REGISTER.read_text(encoding="utf-8")
    assert "_editableNonSelectorHasFocus()" in src
    assert re.search(
        r"export async function restoreSelectorFocusAfterRefresh[\s\S]*?"
        r"if \(_editableNonSelectorHasFocus\(\)\) return null;",
        src,
    )


def test_set_search_now_captures_snapshot_before_cancel_set_search() -> None:
    """[if] programmatic search writes [then] snapshot precedes cancel/setSearch pair, [else stop]."""
    src = PANEL.read_text(encoding="utf-8")
    assert re.search(
        r"function _setSearchNow\(next: string[^)]*\)[^{]*\{\s*"
        r"const selectorSnap = captureSelectorRefreshSnapshot\(\);\s*"
        r"_filterDebounceFor\(activePane\)\.cancel\(\);\s*"
        r"panes\[activePane\]\.setSearch\(next\);",
        src,
        re.DOTALL,
    )
