"""Delivery-layer entry point for ``apps.b2b_sync`` (ADR-NEW-module-contracts).

The B2B Link routes (``apps.webui.server.routes.link_*``, ``b2b_peer``, ``b2b_demo``, PR #16134) build
the relay and role authority and read the continuity maths through this module."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .contract import CONTRACT_VERSION, LaneLead, LinkRelayPeers, LinkRole, LinkRoleAuthority
from .link_continuity import (
    GAP_PERF_KINDS,
    PHASE_ERROR_P95_MAX_MS,
    ContinuityBatchIn,
    ContinuitySample,
    following_phase_errors,
    gaps,
    percentiles,
)
from .link_roles import CLAIM_PARAM_RE, RoleAuthority, claim_param, parse_claim, parse_claim_param

if TYPE_CHECKING:
    from .link_relay import LinkRelay


def __getattr__(name: str) -> Any:
    """Load ``LinkRelay`` on first use: importing this module must not pull in the Link clock."""
    if name == "LinkRelay":
        from .link_relay import LinkRelay

        return LinkRelay
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def new_role_authority(engine_id: str) -> LinkRoleAuthority:
    """A fresh role authority for this engine (Link clock, B2B door)."""
    return RoleAuthority(engine_id)


__all__ = [
    "CLAIM_PARAM_RE",
    "CONTRACT_VERSION",
    "GAP_PERF_KINDS",
    "PHASE_ERROR_P95_MAX_MS",
    "ContinuityBatchIn",
    "ContinuitySample",
    "LaneLead",
    "LinkRelay",
    "LinkRelayPeers",
    "LinkRole",
    "LinkRoleAuthority",
    "RoleAuthority",
    "claim_param",
    "following_phase_errors",
    "gaps",
    "new_role_authority",
    "parse_claim",
    "parse_claim_param",
    "percentiles",
]
