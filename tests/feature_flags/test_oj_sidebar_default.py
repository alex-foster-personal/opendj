"""Issue #16288, PR #16290: OJ is visible to a new user, so assistant.sidebar defaults on.

[if] a fresh flag store on an empty data dir reports assistant.sidebar off [then] fail, [else stop].
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.feature_flags import load_flags
from tests.feature_flags.support import clear_flag_selection_env

pytestmark = [pytest.mark.requirement("WEBUI-16290")]


def test_empty_data_dir_has_assistant_sidebar_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a new user with no flags file cannot see OJ [then] fail."""
    clear_flag_selection_env(monkeypatch)
    store = load_flags(tmp_path)
    assert store.enabled("assistant.sidebar") is True
