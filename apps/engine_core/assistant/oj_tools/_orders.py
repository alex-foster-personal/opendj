"""Build AGENT-03 single orders from CLI token lists; shared by OJ tool modules."""

from __future__ import annotations

from typing import Any

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.opendj_cli.orders import single
from apps.opendj_cli.verbs import InvocationError, parse_invocation


def _cli_order(tokens: list[str]) -> dict[str, Any]:
    """The AGENT-03 single order the CLI parser builds for ``tokens`` (verb first, then key=value arguments)."""
    try:
        return single(parse_invocation(tokens))
    except (InvocationError, ValueError) as exc:
        raise ToolFailure("invalid_arguments", str(exc)) from exc
