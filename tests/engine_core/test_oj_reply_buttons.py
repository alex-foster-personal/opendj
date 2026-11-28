"""OJ's reply buttons (OJ3): the reply_buttons tool checks what OJ offers, the press route runs one button.

Never runs a real delete: the deletion guard is checked by its refusal only.

[if] a button runs a different call than it shows, offers an unknown kind of action, or deletes tracks on one press
[then] the DJ's one click does the wrong thing, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import PRESS_NEEDS_YES_CODE, press_deletes_tracks
from apps.engine_core.assistant.oj_tools.buttons import MAX_BUTTONS, MAX_DESCRIPTION_CHARS, MAX_LABEL_CHARS
from tests.engine_core.oj_tool_rig import OjRig, oj_rig
from tests.engine_core.test_assistant_agent import (
    Page,
    Upstream,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
)
from tests.engine_core.test_oj_duties import ALL, _start, live


@pytest.fixture
def tools(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path) as running:
        yield running


SHOW = {"label": "Show it", "place": {"place": "playlist", "playlist_id": "pl-1"}}
LOAD = {"label": "Load on deck 2", "tool": "deck_load", "arguments": {"deck": 2, "stable_id": "oj-001"}}


def test_reply_buttons_is_a_read_tool_that_answers_the_checked_buttons(tools: OjRig) -> None:
    """[if] OJ offers a jump and a tool call [then] both come back checked, the place in view_open's keys, [else stop]."""
    assert tools.tool("reply_buttons").gate == "read"
    result = tools.run_tool("reply_buttons", {"buttons": [SHOW, LOAD]})
    assert result == {
        "buttons": [
            {"label": "Show it", "place": {"place": "playlist", "playlist_id": "pl-1"}},
            {"label": "Load on deck 2", "tool": "deck_load", "arguments": {"deck": 2, "stable_id": "oj-001"}},
        ]
    }


@pytest.mark.parametrize(
    "buttons",
    [
        [],
        [SHOW, LOAD, {**SHOW, "label": "a"}, {**SHOW, "label": "b"}, {**SHOW, "label": "c"}],
        [{"label": "Both", "tool": "deck_load", "place": SHOW["place"]}],
        [{"label": "Neither"}],
        [{"label": "", "tool": "undo_last"}],
        [{"label": "x" * 40, "tool": "undo_last"}],
        [{"label": "Bad place", "place": {"place": "screen"}}],
        [{"label": "Jump", "tool": "view_open", "arguments": {"place": "mode", "mode": "library"}}],
        [{"label": "More", "tool": "reply_buttons"}],
        [{"label": "Same", "tool": "undo_last"}, {"label": "Same", "tool": "playlist_undo"}],
        [{"label": "Args", "tool": "undo_last", "arguments": "all"}],
        [{"label": "Made up", "tool": "deck_teleport", "arguments": {}}],
        [{"label": "Load Track A on Deck 1", "tool": "deck_load", "arguments": {}}],
    ],
)
def test_a_bad_button_fails_invalid_arguments(tools: OjRig, buttons: list[Any]) -> None:
    """[if] OJ offers none, more than four, a button with two actions or none, a bad label or place, or a jump as a tool [then] invalid_arguments, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        tools.run_tool("reply_buttons", {"buttons": buttons})
    assert caught.value.code == "invalid_arguments"
    assert MAX_BUTTONS == 4


def test_a_press_runs_the_buttons_call_once_without_asking(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a button's call is pressed [then] the page gets exactly that call's order and the answer is its result, [else stop]."""
    with rig(tmp_path, clean_env, Upstream(script=[])) as r, Page(r.engine, playing=False).open() as page:
        answer = httpx.post(
            f"{r.engine}/api/v1/assistant/press", json={"tool": "command", "arguments": {"verb": "play 1"}}
        )
    assert answer.status_code == 200, answer.text
    assert answer.json()["ok"] is True
    assert [o["payload"] for o in page.orders] == [{"type": "play", "playing": True, "deck": 1}]


def test_a_failing_call_answers_ok_false_with_its_error(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the pressed call fails [then] the answer is ok false with the tool's code, never a 500, [else stop]."""
    with rig(tmp_path, clean_env, Upstream(script=[])) as r, Page(r.engine, playing=False).open():
        answer = httpx.post(f"{r.engine}/api/v1/assistant/press", json={"tool": "deck_load", "arguments": {"deck": 9}})
    body = answer.json()
    assert (answer.status_code, body["ok"], body["error"]["code"]) == (200, False, "invalid_arguments")


@pytest.mark.requirement("OJ-17088")
def test_check_press_reads_exactly_one_duty_without_mutating_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] Check is pressed twice [then] each read targets one duty without deck commands, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        first = _start(base, title="First set", watch_only=True)
        second = _start(base, title="Other set", watch_only=True)
        for _ in range(2):
            answer = httpx.post(
                f"{base}/api/v1/assistant/press",
                json={"tool": "duty_list", "arguments": {"duty_id": second["id"]}},
            )
            assert answer.status_code == 200, answer.text
            body = answer.json()
            assert body["ok"] is True and body["error"] is None
            assert body["result"]["id"] == second["id"]
            assert body["result"]["state"] == "live" and body["result"]["actions"] == 0
            assert first["id"] not in json.dumps(body["result"])
            assert "duties" not in body["result"]
        assert page.orders == []


@pytest.mark.requirement("OJ-17088")
def test_check_press_of_a_missing_duty_fails_instead_of_listing_other_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] Check targets a missing duty [then] the read fails and never lists other work, [else stop]."""
    with live(tmp_path, monkeypatch, ALL) as (base, page):
        _start(base, watch_only=True)
        answer = httpx.post(
            f"{base}/api/v1/assistant/press",
            json={"tool": "duty_list", "arguments": {"duty_id": "no-such-duty"}},
        )
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["ok"] is False and body["result"] is None
        assert body["error"]["code"] == "engine_error" and "-> 404" in body["error"]["message"]
        assert page.orders == []


@pytest.mark.parametrize(("tool", "code"), [("no_such_tool", 404), ("reply_buttons", 422), ("view_open", 422)])
def test_a_press_refuses_tools_no_button_may_run(
    tmp_path: Path, clean_env: pytest.MonkeyPatch, tool: str, code: int
) -> None:
    """[if] a press names an unknown tool, more buttons, or a jump [then] it is refused and nothing runs, [else stop]."""
    with rig(tmp_path, clean_env, Upstream(script=[])) as r, Page(r.engine, playing=False).open() as page:
        answer = httpx.post(f"{r.engine}/api/v1/assistant/press", json={"tool": tool, "arguments": {}})
    assert answer.status_code == code
    assert page.orders == []


def test_deleting_tracks_needs_a_second_yes(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a button would delete tracks [then] one press is refused with needs-yes and nothing is written, [else stop]."""
    delete = {"method": "DELETE", "path": "/api/v1/tracks/oj-001"}
    assert press_deletes_tracks("library_write", delete) is True
    assert press_deletes_tracks("library_write", {"method": "POST", "path": "/api/v1/playlists"}) is False
    with rig(tmp_path, clean_env, Upstream(script=[])) as r:
        answer = httpx.post(f"{r.engine}/api/v1/assistant/press", json={"tool": "library_write", "arguments": delete})
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == PRESS_NEEDS_YES_CODE
    assert json.dumps(answer.json()).count("Press again") == 1


@pytest.mark.requirement("OJ-16974")
def test_a_button_keeps_a_short_description(tools: OjRig) -> None:
    """[if] OJ offers a button with a short description [then] the checked button carries it, [else stop]."""
    result = tools.run_tool(
        "reply_buttons",
        {"buttons": [{**SHOW, "description": "  Open the playlist we just made.  "}]},
    )
    assert result["buttons"][0]["description"] == "Open the playlist we just made."


@pytest.mark.requirement("OJ-16974")
def test_a_description_longer_than_the_cap_is_refused_like_a_long_label(tools: OjRig) -> None:
    """[if] a description is longer than the cap [then] reply_buttons refuses it with a plain error, as it does for long labels, [else stop]."""
    assert MAX_DESCRIPTION_CHARS == 120
    with pytest.raises(ToolFailure) as long_label:
        tools.run_tool("reply_buttons", {"buttons": [{**SHOW, "label": "x" * (MAX_LABEL_CHARS + 1)}]})
    with pytest.raises(ToolFailure) as long_desc:
        tools.run_tool(
            "reply_buttons",
            {"buttons": [{**SHOW, "description": "y" * (MAX_DESCRIPTION_CHARS + 1)}]},
        )
    assert long_label.value.code == "invalid_arguments"
    assert long_desc.value.code == "invalid_arguments"
    assert f"longer than {MAX_LABEL_CHARS} characters" in long_label.value.message
    assert f"longer than {MAX_DESCRIPTION_CHARS} characters" in long_desc.value.message
