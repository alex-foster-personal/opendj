"""Claude Sonnet 4.6 computer-use agent loop for Rekordbox USB export.

This module drives a live Rekordbox 7 GUI through the Anthropic
computer-use beta. It is the "skip the format, let Rekordbox do it" path
from ``private-path-redacted``: instead of synthesising the
Pioneer USB format ourselves, we delegate the export clicks to a vision-
capable model.

Architecture
------------

::

    ┌─────────────────┐   tool_use   ┌────────────────────────┐
    │ Claude Sonnet   │─────────────▶│  Actuator              │
    │   (computer     │              │  (cliclick + Quartz)   │
    │    use beta)    │◀─ result ────│                        │
    └─────────────────┘              └────────────────────────┘
           ▲                                   │
           │                                   ▼
           │                             ┌──────────┐
           │                             │ Trace dir│
           │                             └──────────┘
           │
           │ prompt = task spec
           │

Every loop iteration:

1. Send conversation to Claude with the ``computer`` tool available.
2. If Claude returns a ``tool_use`` for the computer tool, dispatch it
   via :class:`Actuator` and feed the result (new screenshot + meta) back
   as a ``tool_result``.
3. If Claude returns a plain ``end_turn`` with no tool use, we stop.
4. Hard cap at ``max_steps`` iterations to prevent runaway loops.

Model + beta selection
----------------------

The Anthropic model list reported these Sonnet candidates at the time of
writing::

    claude-sonnet-4-6         ← current Sonnet (preferred)
    claude-sonnet-4-5-20250929
    claude-sonnet-4-20250514  ← fallback if 4-6 not available

The computer-use beta header is ``computer-use-2025-01-24``. If Anthropic
rolls a newer revision, override via ``beta_header=``.

The read-only agentic stick check (Grok with web search, usb-import-export
skill) and its warning-gated fix proposal live in :mod:`.agent_check`.

Requirement: CAT-06.
"""

from __future__ import annotations

from .agent_actuator import Actuator, Trace, ensure_frontmost  # noqa: F401  # re-exported
from .agent_check import (
    FIX_CONFIRMATION_PHRASE,
    AgentCheckReport,
    AgentFixProposal,
    propose_agentic_fix,
    run_agentic_check,
)
from .agent_loop import run_export_agent
from .agent_messages import resolve_model
from .agent_model import (  # noqa: F401  # re-exported
    COMPUTER_BETA_HEADER,
    COMPUTER_TOOL_TYPE,
    DEFAULT_MODEL_CANDIDATES,
    MAX_STEPS_DEFAULT,
    AgentConfig,
    AgentResult,
)
from .agent_prompt import build_system_prompt

__all__ = [
    "AgentConfig",
    "AgentResult",
    "run_export_agent",
    "build_system_prompt",
    "resolve_model",
    "DEFAULT_MODEL_CANDIDATES",
    "COMPUTER_TOOL_TYPE",
    "COMPUTER_BETA_HEADER",
    "AgentCheckReport",
    "AgentFixProposal",
    "run_agentic_check",
    "propose_agentic_fix",
    "FIX_CONFIRMATION_PHRASE",
]
