"""Agent configuration, result types, and model-selection constants."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger("rb.agent")

# Sonnet candidates in preference order. First one that doesn't 404 wins.
DEFAULT_MODEL_CANDIDATES = (
    "claude-sonnet-4-6",
    "claude-sonnet-4-5-20250929",
    "claude-sonnet-4-20250514",
)

# Computer-use tool version. Must match `computer_YYYYMMDD` in the tool
# spec. Updated to 2025-01-24 per Anthropic's current docs.
COMPUTER_TOOL_TYPE = "computer_20250124"
COMPUTER_BETA_HEADER = "computer-use-2025-01-24"

MAX_STEPS_DEFAULT = 30

# Pricing for Sonnet 4.x computer-use calls. Used only for the end-of-run
# cost estimate; not authoritative — confirm with Anthropic's billing page.
# $ / M tokens as of Apr 2026.
PRICE_IN_PER_M = 3.0
PRICE_OUT_PER_M = 15.0


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #


@dataclass
class AgentConfig:
    playlist: str
    usb_path: str
    dry_run: bool = True
    max_steps: int = MAX_STEPS_DEFAULT
    # Bumped 1280→1920: Sonnet 4.5 accepts this reliably and it keeps
    # small widgets (Sync Manager button) visible after downsampling.
    # Cost delta at 30 screenshots: ~+45k input tokens = +$0.14.
    downsample_width: int = 1920
    trace_dir: Path = Path("apps/sync/usb/pioneer/traces")
    model_candidates: tuple[str, ...] = DEFAULT_MODEL_CANDIDATES
    beta_header: str = COMPUTER_BETA_HEADER
    api_key: str | None = None
    # When set, screenshots are isolated to this app's window (Fix 1).
    # Set to None to always full-display-capture (legacy).
    window_app: str | None = "rekordbox"
    # App to re-activate before clicks (Fix 3). None disables.
    frontmost_app: str | None = "rekordbox"


@dataclass
class AgentResult:
    success: bool
    model: str
    steps: int
    stop_reason: str
    trace_root: Path
    api_calls: list[dict[str, Any]] = field(default_factory=list)
    usage_in_tokens: int = 0
    usage_out_tokens: int = 0
    final_text: str = ""
    action_summaries: list[str] = field(default_factory=list)

    @property
    def estimated_cost_usd(self) -> float:
        return self.usage_in_tokens / 1_000_000 * PRICE_IN_PER_M + self.usage_out_tokens / 1_000_000 * PRICE_OUT_PER_M
