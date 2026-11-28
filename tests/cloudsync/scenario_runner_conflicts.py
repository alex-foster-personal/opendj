"""Conflict review verbs over the hub's real R2 conflict trash (issue #11305).

A scenario that sets the top-level key ``trash: true`` runs with the hub's
conflict trash armed: every LWW loser the hub apply overwrites or rejects is
captured by the real :mod:`apps.sync_hub.conflict_trash` into an
:class:`~tests.cloudsync.conftest.InMemoryAssetS3` store (real object-store
semantics, no network) at a fixed capture instant. Spokes never capture, the
trash is the hub's. Three verbs read and act on it:

* ``list_conflicts`` -- every ``expect`` entry (``table``, ``pk``,
  ``losing_value``) is in the trash as an LWW overwrite.
* ``resolve_conflict`` -- ``keep: this`` keeps the live winner and writes
  nothing; ``keep: other`` re-applies the trashed loser as a fresh edit on the
  acting spoke, which the next sync carries to the hub and every peer.
* ``restore_trash`` -- restore the loser ``after_days`` past its capture.
  ``expect: restored`` writes it back as a fresh edit; ``expect: expired``
  demands the 14-day refusal and that no digest moved.

Each verb is the sim stand-in for one conflict list/resolve/restore twin of
#11303; swapping in the twin changes this module only. Only ``track_fields``
rows (where cues live, as ``cue_points``) are addressable.

The verbs, the ``trash`` key and their loader live here rather than in
``scenario_runner_common``/``scenario_runner_actions``: those two are shared
with the fleet property simulation (``sim_fleet``), which never runs a
conflict verb. :func:`load_scenario` hands a file with no conflict verb and no
``trash`` key straight to the common loader, so the other scenarios load
exactly as before. Imports only ``scenario_runner_common`` and
``scenario_runner_adversarial``, so the harness split stays acyclic.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import yaml

from apps.cloud.config import CloudConfig
from apps.sync_hub import conflict_trash, protocol

from .conftest import InMemoryAssetS3
from .scenario_runner_adversarial import edit_adversarial_table
from .scenario_runner_common import (
    _VALID_ACTIONS,
    Scenario,
    ScenarioError,
    SimRun,
    Step,
    _ensure_spoke,
    _parse_machines,
    _require,
    _require_mapping,
    _require_nonempty_list,
    _resolve_pk,
    client,
)
from .scenario_runner_common import load_scenario as _load_plain_scenario

CONFLICT_ACTIONS: frozenset[str] = frozenset({"list_conflicts", "resolve_conflict", "restore_trash"})

_TRASH_TABLE: str = "track_fields"
_CAPTURED_AT: datetime = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)


@dataclass
class SimTrash:
    """The hub's conflict trash for one scenario run."""

    cfg: CloudConfig
    s3: InMemoryAssetS3
    hub_db: Path
    now: datetime


def _trash_cfg() -> CloudConfig:
    return CloudConfig(
        r2_account_id="sim-account",
        r2_access_key_id="sim-access",
        r2_secret_access_key="sim-secret",
        state_bucket="sim-state",
        audio_bucket="sim-audio",
        hostname="sim-hub",
        bind_host="127.0.0.1",
    )


def _main_db_path(conn: sqlite3.Connection) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()[2]).resolve()


@dataclass(frozen=True)
class ReviewScenario(Scenario):
    """A scenario that may use the conflict verbs; ``trash`` arms the hub's trash."""

    trash: bool = False


# ----- loading ---------------------------------------------------------------


def _parse_review_steps(raw: Any, *, where: str, machine_ids: frozenset[str]) -> tuple[Step, ...]:
    """``scenario_runner_common._parse_steps`` plus the conflict verbs."""
    allowed = _VALID_ACTIONS | CONFLICT_ACTIONS
    steps: list[Step] = []
    for index, raw_entry in enumerate(_require_nonempty_list(raw, where=where)):
        step_where = f"{where}[{index}]"
        entry = _require_mapping(raw_entry, where=step_where)
        action = str(_require(entry, "action", where=step_where))
        if action not in allowed:
            raise ScenarioError(f"{step_where}.action must be one of {sorted(allowed)}, got {action!r}")
        on = str(_require(entry, "on", where=step_where))
        if on not in machine_ids:
            raise ScenarioError(f"{step_where}.on {on!r} is not a declared machine id ({sorted(machine_ids)})")
        raw_args = entry.get("args", {})
        args = _require_mapping(raw_args, where=f"{step_where}.args") if raw_args else {}
        steps.append(Step(on=on, action=action, args=args))
    return tuple(steps)


def _uses_conflict_verbs(top: Mapping[str, Any]) -> bool:
    if "trash" in top:
        return True
    steps = top.get("steps")
    if not isinstance(steps, list):
        return False
    return any(isinstance(step, dict) and step.get("action") in CONFLICT_ACTIONS for step in steps)


def load_scenario(path: Path) -> Scenario:
    """Parse one scenario file, accepting the conflict verbs and ``trash`` key."""
    top = _require_mapping(yaml.safe_load(path.read_text(encoding="utf-8")), where=str(path))
    if not _uses_conflict_verbs(top):
        return _load_plain_scenario(path)
    trash = top.get("trash", False)
    if not isinstance(trash, bool):
        raise ScenarioError(f"{path}: trash must be true or false, got {trash!r}")
    machines = _parse_machines(top.get("machines"), where=f"{path}: machines")
    machine_ids = frozenset(m.id for m in machines)
    return ReviewScenario(
        name=str(_require(top, "name", where=str(path))),
        description=str(_require(top, "description", where=str(path))),
        machines=machines,
        seed=_require_mapping(top.get("seed") or {}, where=f"{path}: seed"),
        steps=_parse_review_steps(top.get("steps"), where=f"{path}: steps", machine_ids=machine_ids),
        expected=_require_mapping(top.get("expected") or {}, where=f"{path}: expected"),
        source=path,
        trash=trash,
    )


# ----- hub capture -----------------------------------------------------------


def _hub_only_capture(trash: SimTrash):  # -> Callable[[sqlite3.Connection], ContextManager]
    """A ``maybe_capture_pass`` that arms the real capture on the hub DB only."""

    @contextmanager
    def capture(conn: sqlite3.Connection) -> Iterator[conflict_trash.ConflictTrashCapture | None]:
        if _main_db_path(conn) != trash.hub_db:
            yield None
            return
        with conflict_trash.capture_pass(conn, trash.cfg, trash.s3, clock=lambda: trash.now) as armed:
            yield armed

    return capture


@contextmanager
def install_hub_trash(run: SimRun) -> Iterator[SimTrash | None]:
    """Arm the hub's conflict trash for the run when the scenario sets ``trash: true``."""
    if not (isinstance(run.scenario, ReviewScenario) and run.scenario.trash):
        yield None
        return
    hub_db = client.state_db_path(run.data_dirs[run.scenario.hub.id]).resolve()
    trash = SimTrash(cfg=_trash_cfg(), s3=InMemoryAssetS3(), hub_db=hub_db, now=_CAPTURED_AT)
    try:
        with mock.patch.object(conflict_trash, "maybe_capture_pass", _hub_only_capture(trash)):
            yield trash
    finally:
        conflict_trash.reset_capture_for_tests()


# ----- trash reads -----------------------------------------------------------


def _armed(trash: SimTrash | None, action: str) -> SimTrash:
    if trash is None:
        raise ScenarioError(f"{action} needs 'trash: true' at the top of the scenario")
    return trash


def _trash_records(trash: SimTrash) -> list[tuple[str, conflict_trash.TrashRecord]]:
    """Every trashed record, decoded at capture time so expired ones still show."""
    keys = [
        key
        for (bucket, key) in trash.s3.store
        if bucket == trash.cfg.state_bucket and key.startswith(f"{conflict_trash.TRASH_PREFIX}/")
    ]
    records = [(key, conflict_trash.restore_record(trash.cfg, trash.s3, key, now=trash.now)) for key in keys]
    return sorted(records, key=lambda item: (item[1].captured_at, item[1].updated_at or "", item[0]))


def _target(run: SimRun, machine: str, args: Mapping[str, Any], action: str) -> tuple[str, ...]:
    table = str(_require(args, "table", where=action))
    if table != _TRASH_TABLE:
        raise ScenarioError(f"{action}: only {_TRASH_TABLE!r} rows are addressable, got {table!r}")
    if "losing_value" not in args:
        raise ScenarioError(f"{action} needs 'losing_value'")
    raw_pk = _require_mapping(_require(args, "pk", where=action), where=f"{action}.pk")
    pk = _resolve_pk(run, table, raw_pk, self_machine=machine)
    return tuple(pk[column] for column in protocol.SPEC_BY_TABLE[table].pk)


def _find_loser(
    trash: SimTrash, pk: tuple[str, ...], losing_value: Any, action: str
) -> tuple[str, conflict_trash.TrashRecord]:
    """The newest LWW-overwrite record for ``pk`` holding ``losing_value``."""
    records = _trash_records(trash)
    matches = [
        (key, record)
        for key, record in records
        if record.table == _TRASH_TABLE
        and record.primary_key == pk
        and record.reason == conflict_trash.REASON_LWW_OVERWRITE
        and json.loads(record.values["value_json"]) == losing_value
    ]
    if not matches:
        held = [(r.table, r.primary_key, r.reason, r.values.get("value_json")) for _, r in records]
        raise ScenarioError(f"{action}: no trashed {_TRASH_TABLE} loser {pk} holding {losing_value!r} (trash: {held})")
    return matches[-1]


def _write_back(run: SimRun, machine: str, record: conflict_trash.TrashRecord) -> None:
    """Re-apply a trashed row's value as a fresh edit on ``machine``."""
    edit_adversarial_table(
        run,
        machine,
        _TRASH_TABLE,
        {
            "stable_id": record.values["stable_id"],
            "field_name": record.values["field_name"],
            "value": json.loads(record.values["value_json"]),
            "source": record.values["source"],
        },
    )


def _live_value(run: SimRun, machine: str, pk: tuple[str, ...]) -> Any:
    conn = run.conn(machine)
    try:
        row = conn.execute(
            "SELECT value_json FROM track_fields WHERE stable_id = ? AND field_name = ? AND deleted_at IS NULL",
            pk,
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise ScenarioError(f"{machine} has no live {_TRASH_TABLE} row {pk}")
    return json.loads(row[0])


def _overall_digest(run: SimRun, machine: str) -> str:
    conn = run.conn(machine)
    try:
        return protocol.sync_digest(conn).overall
    finally:
        conn.close()


# ----- the three verbs -------------------------------------------------------


def _apply_list_conflicts(run: SimRun, armed: SimTrash | None, machine: str, args: Mapping[str, Any]) -> None:
    """Stand-in for the #11303 conflict list twin."""
    trash = _armed(armed, "list_conflicts")
    for raw in _require_nonempty_list(args.get("expect"), where="list_conflicts.expect"):
        entry = _require_mapping(raw, where="list_conflicts.expect[]")
        _find_loser(trash, _target(run, machine, entry, "list_conflicts"), entry["losing_value"], "list_conflicts")


def _apply_resolve_conflict(run: SimRun, armed: SimTrash | None, machine: str, args: Mapping[str, Any]) -> None:
    """Stand-in for the #11303 conflict resolve twin."""
    trash = _armed(armed, "resolve_conflict")
    pk = _target(run, machine, args, "resolve_conflict")
    keep = str(_require(args, "keep", where="resolve_conflict"))
    _key, record = _find_loser(trash, pk, args["losing_value"], "resolve_conflict")
    if keep == "this":
        live = _live_value(run, run.scenario.hub.id, pk)
        if live == args["losing_value"]:
            raise ScenarioError(f"resolve_conflict keep: this, but the hub already holds the loser {live!r}")
    elif keep == "other":
        _write_back(run, machine, record)
    else:
        raise ScenarioError(f"resolve_conflict.keep must be 'this' or 'other', got {keep!r}")


def _apply_restore_trash(run: SimRun, armed: SimTrash | None, machine: str, args: Mapping[str, Any]) -> None:
    """Stand-in for the #11303 trash restore twin."""
    trash = _armed(armed, "restore_trash")
    pk = _target(run, machine, args, "restore_trash")
    after_days = _require(args, "after_days", where="restore_trash")
    if isinstance(after_days, bool) or not isinstance(after_days, int | float):
        raise ScenarioError(f"restore_trash.after_days must be a number, got {after_days!r}")
    expect = str(_require(args, "expect", where="restore_trash"))
    key, record = _find_loser(trash, pk, args["losing_value"], "restore_trash")
    at = record.captured_at + timedelta(days=after_days)
    if expect == "restored":
        try:
            restored = conflict_trash.restore_record(trash.cfg, trash.s3, key, now=at)
        except conflict_trash.ExpiredTrashError as exc:
            raise ScenarioError(f"restore_trash expected a restore after {after_days} days: {exc}") from exc
        _write_back(run, machine, restored)
    elif expect == "expired":
        watched = (run.scenario.hub.id, machine)
        before = {name: _overall_digest(run, name) for name in watched}
        try:
            conflict_trash.restore_record(trash.cfg, trash.s3, key, now=at)
        except conflict_trash.ExpiredTrashError:
            pass
        else:
            raise ScenarioError(f"restore_trash: {pk} is still restorable after {after_days} days")
        after = {name: _overall_digest(run, name) for name in watched}
        if after != before:
            raise ScenarioError(f"restore_trash: an expired restore changed digests {before} -> {after}")
    else:
        raise ScenarioError(f"restore_trash.expect must be 'restored' or 'expired', got {expect!r}")


def _dispatch_conflict_step(run: SimRun, trash: SimTrash | None, step: Step) -> None:
    if step.action == "list_conflicts":
        _apply_list_conflicts(run, trash, step.on, step.args)
    elif step.action == "resolve_conflict":
        _ensure_spoke(run, step.on, step.action)
        _apply_resolve_conflict(run, trash, step.on, step.args)
    elif step.action == "restore_trash":
        _ensure_spoke(run, step.on, step.action)
        _apply_restore_trash(run, trash, step.on, step.args)
    else:
        raise ScenarioError(f"unknown conflict action {step.action!r}")


def execute_conflict_step(run: SimRun, trash: SimTrash | None, index: int, step: Step) -> None:
    """Run one conflict verb, prefixing any failure with its step like ``_execute_step``."""
    try:
        _dispatch_conflict_step(run, trash, step)
    except ScenarioError as exc:
        raise ScenarioError(f"steps[{index}] ({step.action} on {step.on}): {exc}") from exc


__all__ = [
    "CONFLICT_ACTIONS",
    "ReviewScenario",
    "SimTrash",
    "execute_conflict_step",
    "install_hub_trash",
    "load_scenario",
]
