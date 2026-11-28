"""Agentic USB check: read-only end to end, skill-prompted, web search on; fix gated (#11168).

Linux-safe (no Quartz): the stick is a tree under ``tmp_path`` and the model
call is the module's injected ``chat`` seam, so no key or network is needed.

[if] the agentic check writes the stick or skips the skill [then] fail, [else stop].
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from apps.shared import xai_json
from apps.shared.xai_json import XaiConfig
from apps.sync.usb.pioneer import agent as agent_facade
from apps.sync.usb.pioneer import agent_check
from apps.sync.usb.pioneer.agent_check import (
    FIX_CONFIRMATION_PHRASE,
    GROK_WEB_TOOLS,
    AgentReplyInvalid,
    FixNotConfirmed,
    ReadOnlyStick,
    StickPathEscape,
    parse_agent_reply,
    propose_agentic_fix,
    run_agentic_check,
)

pytestmark = pytest.mark.requirement("USB-16845")

_CFG = XaiConfig(api_key="test-key", base_url="http://xai.invalid/v1", model="grok-test")
_REPLY = {
    "summary": "export.pdb present; no OneLibrary database",
    "findings": [{"severity": "warn", "message": "no exportLibrary.db", "path": "PIONEER/rekordbox"}],
    "fix_suggestions": ["Re-export from rekordbox 7 to write exportLibrary.db"],
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _make_stick(tmp_path: Path) -> Path:
    stick = tmp_path / "GIG-A"
    rekordbox = stick / "PIONEER" / "rekordbox"
    rekordbox.mkdir(parents=True)
    (rekordbox / "export.pdb").write_bytes(b"pdb" * 100)
    anlz = stick / "PIONEER" / "USBANLZ" / "P001"
    anlz.mkdir(parents=True)
    (anlz / "ANLZ0000.DAT").write_bytes(b"anlz")
    (stick / "Contents").mkdir()
    (stick / "Contents" / "track.mp3").write_bytes(b"mp3")
    return stick


def _snapshot(root: Path) -> dict[str, tuple[int, int, str]]:
    return {
        str(path.relative_to(root)): (
            path.stat().st_size,
            path.stat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class _FakeChat:
    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> tuple[dict[str, Any], str]:
        self.calls.append(kwargs)
        return self.reply, "grok-test"


def test_agentic_check_never_opens_the_stick_for_writing_and_leaves_it_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] agentic check runs [then] fail if any write syscall reaches the mount or a file changes, [else stop]."""
    stick = _make_stick(tmp_path)
    before = _snapshot(stick)
    root = os.path.realpath(stick)
    opened: list[tuple[str, int]] = []
    real_open = os.open

    def spy_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if os.path.realpath(os.fspath(path)).startswith(root):
            opened.append((os.fspath(path), flags))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    report = run_agentic_check(volume_id="vol:A", mount_root=stick, health=None, chat=_FakeChat(_REPLY), config=_CFG)
    assert [entry for entry in opened if entry[1] & _WRITE_FLAGS] == []
    assert _snapshot(stick) == before
    assert report.read_only is True
    assert report.inventory["has_pioneer"] is True
    assert report.inventory["export_pdb_bytes"] == 300
    assert report.inventory["export_library_db_bytes"] is None
    assert report.inventory["anlz_files"] == 1


def test_agentic_check_uses_the_usb_import_export_skill_and_web_search(tmp_path: Path) -> None:
    """[if] agentic check runs [then] fail if its prompt lacks the usb-import-export skill or web search is off, [else stop]."""
    chat = _FakeChat(_REPLY)
    health = {"volume_id": "vol:A", "deck_classes": []}
    report = run_agentic_check(
        volume_id="vol:A", mount_root=_make_stick(tmp_path), health=health, chat=chat, config=_CFG
    )
    system = chat.calls[0]["system"]
    assert "# USB import / export (local)" in system
    assert "USB / vendor-DB safety (Check vs Fix)" in system
    assert "**Check** mode" in system
    assert json.loads(chat.calls[0]["user"])["deck_health"] == health
    assert report.skill == "usb-import-export"
    assert report.mode == "check"
    assert report.to_dict()["findings"][0]["severity"] == "warn"


def test_default_chat_sends_the_web_search_tool_to_the_responses_api() -> None:
    """[if] the check's default model call runs [then] fail if it skips the Responses API web_search tool, [else stop]."""
    sent: list[tuple[str, dict[str, Any]]] = []

    def fake_urlopen(req: Any, _timeout: float) -> io.BytesIO:
        sent.append((req.full_url, json.loads(req.data)))
        content = [{"type": "output_text", "text": json.dumps(_REPLY)}]
        return io.BytesIO(
            json.dumps({"model": "grok-test", "output": [{"type": "message", "content": content}]}).encode()
        )

    raw, model = xai_json.responses_json(
        system="s", user="u", tools=list(GROK_WEB_TOOLS), config=_CFG, urlopen=fake_urlopen
    )
    assert raw == _REPLY and model == "grok-test"
    assert sent[0][0] == "http://xai.invalid/v1/responses"
    assert sent[0][1]["tools"] == [{"type": "web_search"}]
    assert agent_check._grok_with_web.__module__ == agent_check.__name__


def test_check_needs_an_xai_key_without_an_injected_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] no XAI_API_KEY is set [then] fail if the check silently runs without a model, [else stop]."""
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="XAI_API_KEY"):
        run_agentic_check(volume_id="vol:A", mount_root=_make_stick(tmp_path), health=None, chat=_FakeChat(_REPLY))


def test_read_only_stick_refuses_paths_that_leave_the_root(tmp_path: Path) -> None:
    """[if] a path or symlink leaves the stick root [then] fail if the read-only view follows it, [else stop]."""
    stick = _make_stick(tmp_path)
    (tmp_path / "outside.txt").write_text("x")
    (stick / "escape").symlink_to(tmp_path / "outside.txt")
    view = ReadOnlyStick(stick)
    with pytest.raises(StickPathEscape):
        view.stat("../outside.txt")
    with pytest.raises(StickPathEscape):
        view.stat("escape")
    assert not any(hasattr(view, name) for name in ("write", "write_bytes", "rename", "unlink", "remove"))


@pytest.mark.parametrize(
    "reply",
    [
        {"summary": "s", "fix_suggestions": []},
        {"summary": "s", "findings": [{"severity": "critical", "message": "m", "path": None}], "fix_suggestions": []},
        {"summary": 1, "findings": [], "fix_suggestions": []},
        {"summary": "s", "findings": [], "fix_suggestions": "redo"},
    ],
)
def test_parse_agent_reply_refuses_a_wrong_shape(reply: dict[str, Any]) -> None:
    """[if] the model reply misses a key or has an unknown severity [then] fail if it is accepted with defaults, [else stop]."""
    with pytest.raises(AgentReplyInvalid):
        parse_agent_reply(reply)


@pytest.mark.parametrize("confirmation", ["", "yes", "ok fix it"])
def test_fix_refuses_without_the_warning_confirmation(confirmation: str) -> None:
    """[if] the warning modal was not confirmed [then] fail if the fix runs, [else stop]."""
    with pytest.raises(FixNotConfirmed):
        propose_agentic_fix(volume_id="vol:A", fix_suggestions=["step"], confirmation=confirmation)


def test_confirmed_fix_returns_unapplied_steps() -> None:
    """[if] the warning is confirmed [then] fail if this slice claims it wrote anything to the stick, [else stop]."""
    proposal = propose_agentic_fix(
        volume_id="vol:A", fix_suggestions=["Re-export"], confirmation=f"  {FIX_CONFIRMATION_PHRASE.upper()} "
    )
    assert proposal.applied is False
    assert proposal.to_dict()["steps"] == ["Re-export"]
    assert "Nothing was written" in proposal.note


def test_agent_facade_re_exports_the_check() -> None:
    """[if] the agent facade drops the check re-exports [then] fail, [else stop]."""
    assert agent_facade.run_agentic_check is run_agentic_check
    assert agent_facade.propose_agentic_fix is propose_agentic_fix
