"""Public contract of ``apps.b2b_sync`` (ADR-NEW-module-contracts).

Code outside the package imports only this module, and delivery code may also import
``apps.b2b_sync.http``. It names what the Link clock reads off the running relay and the
engine's on-air/following role, as Protocols, so no caller reaches ``link_relay`` (which pulls
in ``apps.ableton_link``) or ``link_roles``.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from pydantic import JsonValue

CONTRACT_VERSION = "b2b_sync/1"

LinkRole = Literal["on_air", "following"]
#: LINKLANE-01: whose grid the shared lane draws, from this engine's side.
LaneLead = Literal["self", "peer"]


@runtime_checkable
class LinkRelayPeers(Protocol):
    """What delivery reads off the running Link relay (B2BRELAY-01)."""

    def relay_peers(self) -> int: ...


@runtime_checkable
class LinkRoleAuthority(Protocol):
    """The engine's on-air/following role as the Link clock reads it (LINKROLE-01)."""

    def snapshot(self) -> dict[str, JsonValue]: ...

    def lane_lead(self, *, now_s: float) -> tuple[LaneLead, str]: ...


__all__ = [
    "CONTRACT_VERSION",
    "LaneLead",
    "LinkRelayPeers",
    "LinkRole",
    "LinkRoleAuthority",
]
