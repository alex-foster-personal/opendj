"""The spoke's hello: who this machine is, and what the hub says it speaks.

Split from :mod:`apps.sync_hub.client_orchestration` (#16332, behaviour and
wire bytes unchanged). One sync opens with this exchange before any row
moves: the spoke registers its machine identity, posts its machine row,
schema and wire versions and capabilities, and validates the hub's answer.
A hub on another sync wire refuses here as :class:`SyncVersionMismatch`,
before anything is pushed. The public surface stays
:mod:`apps.sync_hub.client`.

``state_schema`` and ``wire_version`` are read as module attributes at call
time, so a test that rebinds them on this module moves what the hello sends
and checks.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from apps.shared.state import machine_identity
from apps.shared.state import schema as state_schema
from apps.sync_hub import capabilities, engine, spoke_credential, wire_version
from apps.sync_hub.client_transport_ops import _int_from, _local_machine_row, _machines_from
from apps.sync_hub.sync_timing import PhaseTimer
from apps.sync_hub.transport import (
    API_PREFIX,
    PUSH_TIMEOUT_S,
    HttpTransport,
    HubTransport,
    SyncTransportError,
)

log = logging.getLogger("apps.sync_hub.client")


class SyncVersionMismatch(RuntimeError):
    """The hub speaks a different ``WIRE_VERSION`` (or, pre-split, schema).

    See :mod:`apps.sync_hub.wire_version`: a hub on another SCHEMA_VERSION
    but the same wire version is NOT a mismatch.
    """


@dataclass(frozen=True)
class HubHello:
    """What one hello settled: this machine's id and the hub's answer."""

    machine_id: str
    hub_machine_id: str
    hub_seq: int
    hub_generation: str
    #: The hub's advertised capability list; None when it sent none or a non-list.
    hub_capabilities: list[str] | None


def spoke_channel(data_dir: Path, hub_url: str, transport: HubTransport | None) -> HubTransport:
    """``transport`` when given, else HTTP to ``hub_url`` with this spoke's credential."""
    if transport is not None:
        return transport
    return HttpTransport(
        hub_url,
        bearer=spoke_credential.read_credential(Path(data_dir)),
        push_timeout_s=PUSH_TIMEOUT_S,
    )


def say_hello(
    channel: HubTransport,
    conn: sqlite3.Connection,
    data_dir: Path,
    name: str | None,
    timer: PhaseTimer,
) -> HubHello:
    """Register this machine, exchange hello with the hub, and validate the answer.

    Raises :class:`SyncVersionMismatch` for a hub on another sync wire and
    :class:`SyncTransportError` for a hello missing its required metadata,
    before any row moves.
    """
    identity = machine_identity.register_machine(conn, data_dir=Path(data_dir), name=name)
    local_machine = _local_machine_row(conn, identity.machine_id)

    with timer.span("hello"):
        hello = channel.post(
            f"{API_PREFIX}/hello",
            {
                "machine": local_machine.to_wire(),
                "schema_version": state_schema.SCHEMA_VERSION,
                "wire_version": wire_version.WIRE_VERSION,
                "machines": [machine.to_wire() for machine in engine.machines_snapshot(conn)],
                "capabilities": list(capabilities.THIS_BUILD),
            },
        )
    # Absent means a pre-split hub, judged on schema; never read as "same".
    _validate_hello(hello)
    hub_machine_id = hello.get("hub_machine_id")
    # Same owner scoping as the pull merge: the hub authored the hello
    # snapshot, so this spoke's own row is never overwritten from it. That
    # is what stops a spoke re-poisoning itself on every sync (round 3 R1).
    engine.merge_machines(conn, _machines_from(hello, "hello"), caller_id=hub_machine_id)
    hub_seq = _int_from(hello, "seq", "hello")
    hub_generation = hello.get("hub_generation")
    advertised = hello.get("capabilities")
    hub_capabilities = advertised if isinstance(advertised, list) else None
    _log_hub_build(hub_machine_id, advertised)
    spoke_credential.log_hub_verdict(hub_machine_id, hello.get("credential"))
    spoke_credential.record_credential_notice(Path(data_dir), hub_machine_id, hello.get("credential"))
    # _validate_hello has proved both ids non-empty strings; cast only tells mypy.
    return HubHello(
        identity.machine_id,
        cast(str, hub_machine_id),
        hub_seq,
        cast(str, hub_generation),
        hub_capabilities,
    )


def _log_hub_build(hub_machine_id: str, advertised: object) -> None:
    """Say once per sync whether the hub understands a partial answer.

    Nothing is gated on this -- an un-upgraded hub protects itself by
    REFUSING (422), and that refusal propagates out of ``run_sync`` before
    any watermark is written, so this spoke loses nothing either way. It is
    logged because a fleet mid-rollout otherwise gives an operator no way to
    tell "the hub is old" from "the hub is broken", and the two have
    different fixes.

    ``advertised`` is deliberately untyped: an older hub sends no field at
    all, and that is UNKNOWN rather than an empty capability set.
    """
    if advertised is None:
        log.warning(
            "hub %s advertises no protocol capabilities, so it is on a build "
            "before quarantine/v1: it will REFUSE (422) any push, pull or "
            "digest it cannot answer in full, rather than holding one row "
            "back. Nothing is lost by that -- a refused push leaves this "
            "machine's fence where it was -- but the sync will not complete "
            "until that hub is repaired or upgraded.",
            hub_machine_id,
        )
        return
    caps = advertised if isinstance(advertised, list) else []
    if not capabilities.understands_quarantine(caps):
        log.warning(
            "hub %s advertises %r, which does not include %r; it will refuse rather than answer partially.",
            hub_machine_id,
            advertised,
            capabilities.QUARANTINE_V1,
        )
    if caps and not capabilities.understands_hash_pending(caps):
        log.warning(
            "hub %s advertises %r, which does not include %r; it will REFUSE "
            "(422) any push carrying hash_pending rows. Upgrade the hub before "
            "retrying.",
            hub_machine_id,
            advertised,
            capabilities.HASH_PENDING_V1,
        )


def _validate_hello(hello: Mapping[str, object]) -> None:
    """Validate the required hello metadata before the sync can continue."""
    hub_wire = hello.get("wire_version")
    if hub_wire is not None and not isinstance(hub_wire, int):
        raise SyncTransportError("hello response carries a non-integer 'wire_version'")
    refusal = wire_version.incompatibility(
        hub_wire,
        _int_from(hello, "schema_version", "hello"),
        peer="hub",
    )
    if refusal is not None:
        raise SyncVersionMismatch(refusal.message)
    hub_machine_id = hello.get("hub_machine_id")
    if not isinstance(hub_machine_id, str) or not hub_machine_id:
        raise SyncTransportError("hello response lacks a hub_machine_id")
    hub_generation = hello.get("hub_generation")
    if not isinstance(hub_generation, str) or not hub_generation:
        raise SyncTransportError("hello response lacks a hub_generation")
