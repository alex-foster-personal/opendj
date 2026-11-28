"""Restart step of scripts/hotfix_installed_app.py: the quit never waits on the app's quit question.

[if] a deck is loaded when a hot fix restarts the app [then] the quit goes through the lifecycle force route, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from scripts import hotfix_installed_app as hf

pytestmark = pytest.mark.requirement("DEVLOOP-15671")


class _Reply:
    def __init__(self, status: int) -> None:
        self.status = status

    def __enter__(self) -> _Reply:
        return self

    def __exit__(self, *_: object) -> None:
        return None


def test_force_quit_posts_force_true_to_the_lifecycle_route() -> None:
    """[if] the hot fix asks the app to quit [then] it POSTs {"force": true} to /api/v1/lifecycle/quit, [else stop]."""
    seen: list[Any] = []

    def opener(request: Any, timeout: float) -> _Reply:
        seen.append(request)
        return _Reply(200)

    hf.request_force_quit("http://127.0.0.1:7700", opener)
    (request,) = seen
    assert request.full_url == "http://127.0.0.1:7700/api/v1/lifecycle/quit"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"force": True}


def test_a_refused_force_quit_raises() -> None:
    """[if] the lifecycle route answers anything but 200 [then] the quit request fails loudly, [else stop]."""
    with pytest.raises(hf.HotfixError, match="answered 422"):
        hf.request_force_quit("http://127.0.0.1:7700", lambda request, timeout: _Reply(422))


def test_restart_uses_the_force_route_and_never_applescript_when_the_engine_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """[if] the engine answers the force quit [then] restart_app runs no osascript and relaunches with open, [else stop]."""
    calls: list[str] = []
    pids = iter([[101], []])
    monkeypatch.setattr(hf, "_app_pids", lambda app: next(pids))
    monkeypatch.setattr(hf.platform, "node", lambda: "not-the-studio")
    monkeypatch.setattr(hf, "request_force_quit", lambda url: calls.append(f"force {url}"))
    monkeypatch.setattr(hf, "_run", lambda argv, timeout: calls.append(argv[0]))

    class _Done:
        returncode = 0

    monkeypatch.setattr(hf.subprocess, "run", lambda argv, **kw: calls.append(argv[0]) or _Done())
    hf.restart_app(Path("/Applications/Open DJ.app"), "http://127.0.0.1:7700")
    assert calls == ["force http://127.0.0.1:7700", "/usr/bin/open"]
