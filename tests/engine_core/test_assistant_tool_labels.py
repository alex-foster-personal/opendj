"""Every OJ tool has a card and pill sentence in the panel (agent-labels*.ts).

[if] a tool has no label [then] his chat shows a raw name like mixer_crossfader (value: 0.5), [else stop].
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apps.engine_core.assistant.api import ALL_TOOLS

pytestmark = pytest.mark.requirement("OJ-16243")

LABEL_DIR = Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/assistant"
#: The tables toolLabel reads; a key is a tab-indented `name:` line.
LABEL_FILES = ("agent-labels.ts", "agent-labels-typed.ts", "agent-labels-typed-2.ts", "agent-labels-typed-3.ts")


def test_every_tool_has_a_label() -> None:
    """[if] a server tool has no label entry [then] the pill falls back to its raw name, [else stop]."""
    source = "".join((LABEL_DIR / name).read_text(encoding="utf-8") for name in LABEL_FILES)
    keys = set(re.findall(r"^\t([a-z][a-z0-9_]*):", source, re.M))
    missing = sorted(spec.name for spec in ALL_TOOLS if spec.name not in keys)
    assert missing == [], f"add a sentence for {missing} in agent-labels-typed-3.ts"


def test_a_layout_preset_is_not_described_as_a_mode() -> None:
    """[if] the layout tool reads like a mode switch [then] OJ tells him it switched mode when it did not, [else stop]."""
    spec = next(spec for spec in ALL_TOOLS if spec.name == "view_layout_preset")
    assert "not a mode" in spec.description
