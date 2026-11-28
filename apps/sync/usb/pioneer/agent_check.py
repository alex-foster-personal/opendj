"""Agentic USB stick check (read-only) and the warning-gated fix proposal (#11168, refs #328).

Check runs Grok with web search in the harness. Its system prompt is the
``usb-import-export`` skill plus the ``usb-vendor-db-safety`` Check/Fix rules,
and its only view of the stick is :class:`ReadOnlyStick`, which opens files
only list and stat calls and has no write, rename or unlink method. The model gets no
tool that reaches the mount; it reads the inventory this module collected.

Fix is never the default. :func:`propose_agentic_fix` refuses without the
confirmation phrase the warning modal sends, and in this slice it returns the
proposed steps with ``applied=False``: nothing is written to the stick yet.
"""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from apps.shared.xai_json import XaiConfig, load_xai_config, responses_json

SKILL_NAME = "usb-import-export"
SKILL_FILES: tuple[str, ...] = (
    "private-path-redacted",
    "private-path-redacted",
    "private-path-redacted",
)
FIX_CONFIRMATION_PHRASE = "yes i understand"
#: xAI server-side web search; Responses API only (docs.x.ai developers/tools/web-search, Tue 24 Nov 2026).
GROK_WEB_TOOLS: tuple[dict[str, Any], ...] = ({"type": "web_search"},)
MAX_LISTED_ENTRIES = 400
AGENT_CHECK_TIMEOUT_S = 180.0
SEVERITIES = frozenset({"info", "warn", "fail"})
FIX_NOT_APPLIED_NOTE = (
    "Fix writes are not built yet; these are the steps the agent proposes, per the "
    "usb-vendor-db-safety Fix preflight. Nothing was written."
)
_REPO_ROOT = Path(__file__).resolve().parents[4]
_PDB = "PIONEER/rekordbox/export.pdb"
_ONELIBRARY = "PIONEER/rekordbox/exportLibrary.db"

ChatFn = Callable[..., tuple[dict[str, Any], str]]


class StickPathEscape(ValueError):
    """A path left the stick root (``..`` or a symlink pointing outside)."""


class AgentReplyInvalid(ValueError):
    """The model reply does not match the required report shape."""


class FixNotConfirmed(PermissionError):
    """Fix was asked for without the warning-modal confirmation phrase."""


# ----- read-only stick view -------------------------------------------------


class ReadOnlyStick:
    """Read methods only. Every path resolves under the root or raises :class:`StickPathEscape`."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(os.path.realpath(os.fspath(root)))

    def _resolve(self, rel: str) -> Path:
        target = Path(os.path.realpath(self.root / rel))
        if target != self.root and self.root not in target.parents:
            raise StickPathEscape(rel)
        return target

    def list_dir(self, rel: str = "") -> list[os.DirEntry[str]]:
        with os.scandir(self._resolve(rel)) as entries:
            return sorted(entries, key=lambda entry: entry.name.lower())

    def stat(self, rel: str) -> os.stat_result | None:
        target = self._resolve(rel)
        return target.stat() if target.exists() else None


def collect_stick_inventory(stick: ReadOnlyStick) -> dict[str, Any]:
    """Top-level listing, Pioneer DB sizes, ANLZ count and a capped walk; reads only."""
    top = [{"name": entry.name, "dir": entry.is_dir(follow_symlinks=False)} for entry in stick.list_dir()]
    total = 0
    anlz = 0
    truncated = False
    for _dirpath, dirnames, filenames in os.walk(stick.root, followlinks=False):
        dirnames.sort()
        anlz += sum(1 for name in filenames if name.upper().startswith("ANLZ"))
        total += len(filenames) + len(dirnames)
        if total >= MAX_LISTED_ENTRIES:
            truncated = True
            break
    pdb = stick.stat(_PDB)
    onelibrary = stick.stat(_ONELIBRARY)
    return {
        "top_level": top,
        "has_pioneer": stick.stat("PIONEER") is not None,
        "export_pdb_bytes": pdb.st_size if pdb else None,
        "export_library_db_bytes": onelibrary.st_size if onelibrary else None,
        "anlz_files": anlz,
        "entries_counted": min(total, MAX_LISTED_ENTRIES),
        "truncated": truncated,
    }


# ----- prompt and reply -----------------------------------------------------


def load_skill_prompt(repo_root: Path = _REPO_ROOT) -> str:
    """Check-mode system prompt built from the skill files; a missing file raises ``FileNotFoundError``."""
    skill_text = "\n\n".join(f"<<< {rel} >>>\n{(repo_root / rel).read_text(encoding='utf-8')}" for rel in SKILL_FILES)
    return (
        f"You are in **Check** mode of the {SKILL_NAME} skill for a DJ USB stick. You only read: never propose "
        "to run a write now, and never claim a change was made. Use web search for vendor format facts "
        "(Pioneer CDJ/XDJ, rekordbox) when it sharpens a finding. Suggested repairs go in fix_suggestions only; "
        "they run later in Fix mode after the operator confirms a warning.\n\n"
        f"{skill_text}\n\n"
        'Reply with ONE JSON object: {"summary": str, "findings": [{"severity": "info"|"warn"|"fail", '
        '"message": str, "path": str|null}], "fix_suggestions": [str]}.'
    )


@dataclass(frozen=True)
class Finding:
    severity: Literal["info", "warn", "fail"]
    message: str
    path: str | None


def parse_agent_reply(raw: dict[str, Any]) -> tuple[str, tuple[Finding, ...], tuple[str, ...]]:
    """Strict parse of the model reply; any missing key, wrong type or unknown severity raises."""
    summary = raw.get("summary")
    findings = raw.get("findings")
    suggestions = raw.get("fix_suggestions")
    if not isinstance(summary, str):
        raise AgentReplyInvalid("summary must be a string")
    if not isinstance(findings, list):
        raise AgentReplyInvalid("findings must be a list")
    if not isinstance(suggestions, list) or not all(isinstance(item, str) for item in suggestions):
        raise AgentReplyInvalid("fix_suggestions must be a list of strings")
    parsed: list[Finding] = []
    for item in findings:
        if not isinstance(item, dict):
            raise AgentReplyInvalid("each finding must be an object")
        severity, message, path = item.get("severity"), item.get("message"), item.get("path")
        if severity not in SEVERITIES:
            raise AgentReplyInvalid(f"unknown severity {severity!r}")
        if not isinstance(message, str) or not (path is None or isinstance(path, str)):
            raise AgentReplyInvalid("finding message must be a string and path a string or null")
        parsed.append(Finding(severity=severity, message=message, path=path))
    return summary, tuple(parsed), tuple(suggestions)


# ----- check ----------------------------------------------------------------


@dataclass(frozen=True)
class AgentCheckReport:
    volume_id: str
    model: str
    summary: str
    findings: tuple[Finding, ...]
    fix_suggestions: tuple[str, ...]
    inventory: dict[str, Any] = field(default_factory=dict)
    mode: Literal["check"] = "check"
    skill: str = SKILL_NAME
    read_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self) | {
            "findings": [dataclasses.asdict(item) for item in self.findings],
            "fix_suggestions": list(self.fix_suggestions),
        }


def _grok_with_web(*, system: str, user: str, config: XaiConfig) -> tuple[dict[str, Any], str]:
    return responses_json(system=system, user=user, config=config, tools=list(GROK_WEB_TOOLS))


def run_agentic_check(
    *,
    volume_id: str,
    mount_root: str | Path,
    health: dict[str, Any] | None,
    chat: ChatFn = _grok_with_web,
    config: XaiConfig | None = None,
    repo_root: Path = _REPO_ROOT,
) -> AgentCheckReport:
    """Collect a read-only inventory, ask Grok (web search on) under the skill prompt, parse strictly."""
    system = load_skill_prompt(repo_root)
    cfg = config or dataclasses.replace(load_xai_config(), timeout_s=AGENT_CHECK_TIMEOUT_S)
    inventory = collect_stick_inventory(ReadOnlyStick(mount_root))
    user = json.dumps({"volume_id": volume_id, "inventory": inventory, "deck_health": health}, indent=2)
    raw, model = chat(system=system, user=user, config=cfg)
    summary, findings, suggestions = parse_agent_reply(raw)
    return AgentCheckReport(
        volume_id=volume_id,
        model=model,
        summary=summary,
        findings=findings,
        fix_suggestions=suggestions,
        inventory=inventory,
    )


# ----- fix (warning-gated, proposal only) -----------------------------------


@dataclass(frozen=True)
class AgentFixProposal:
    volume_id: str
    steps: tuple[str, ...]
    mode: Literal["fix"] = "fix"
    applied: bool = False
    note: str = FIX_NOT_APPLIED_NOTE

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self) | {"steps": list(self.steps)}


def propose_agentic_fix(
    *, volume_id: str, fix_suggestions: list[str] | tuple[str, ...], confirmation: str
) -> AgentFixProposal:
    """Refuse without the exact phrase; otherwise return the check's suggestions as unapplied steps."""
    if confirmation.strip().lower() != FIX_CONFIRMATION_PHRASE:
        raise FixNotConfirmed(f"fix needs the warning confirmation {FIX_CONFIRMATION_PHRASE!r}")
    return AgentFixProposal(volume_id=volume_id, steps=tuple(fix_suggestions))
