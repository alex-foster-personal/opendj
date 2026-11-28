"""OJ approval modes: ticked groups run confirm tools without asking; the rest still asks (OJ-15336).

Design: .tmp/oj-mon16/APPROVAL-MODES.md in the lanes checkout. Never runs a real
delete: the always-ask list is checked by placement, not by running it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.engine_core.assistant import approval_modes as am
from apps.engine_core.assistant.agent_contract import AgentIn, ToolCall
from apps.engine_core.assistant.api import ALL_TOOLS
from tests.engine_core.test_assistant_agent import (
    USER,
    Page,
    Upstream,
    _types,
    call_frames,
    clean_env,  # noqa: F401  # pytest fixture, used by name
    rig,
    text_frames,
)


def _call(name: str, **arguments: object) -> ToolCall:
    return ToolCall(id="c1", name=name, arguments=arguments)


# ----- placement ------------------------------------------------------------------
@pytest.mark.requirement("OJ-15336")
def test_every_confirm_tool_is_in_exactly_one_group_or_always_asks() -> None:
    """[if] a new confirm tool is placed nowhere [then] nobody decided whether it may run unasked, [else stop]."""
    for spec in ALL_TOOLS:
        homes = [g.id for g in am.GROUPS if spec.name in g.tools] + (["always"] if spec.name in am.ALWAYS_ASKS else [])
        if spec.gate == "confirm" and spec.name != "command":
            assert len(homes) == 1, f"{spec.name} is in {homes or 'no group'}: place it in approval_modes.py"
        elif spec.gate == "read":
            assert homes == [], f"{spec.name} reads; it never asks, so it belongs to no group"
    known = {spec.name for spec in ALL_TOOLS}
    placed = set().union(*(g.tools for g in am.GROUPS), am.ALWAYS_ASKS)
    assert placed <= known, f"groups name tools that do not exist: {sorted(placed - known)}"


@pytest.mark.requirement("OJ-15336")
@pytest.mark.requirement("OJ-16233")
@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("DELETE", "/api/v1/tracks/abc", None),
        ("DELETE", "/api/v1/playlists/p1", None),
        ("POST", "/api/v1/tracks/abc:delete", None),
        ("POST", "/api/v1/tracks/abc:remove", None),
        ("POST", "/api/v1/reconcile/broken:remove", None),
        ("POST", "/api/v1/tracks/abc/%3Adelete", None),
        ("PATCH", "/api/v1/tracks/abc", {"deleted": True}),
        ("delete", "/api/v1/tracks/abc", None),
    ],
)
def test_a_track_deletion_always_asks_even_with_everything_ticked(method: str, path: str, body: object) -> None:
    """[if] library_write deletes unasked with every box ticked [then] OJ can delete tracks unasked, [else stop]."""
    args: dict[str, object] = {"method": method, "path": path}
    if body is not None:
        args["body"] = body
    assert am.preapproved(_call("library_write", **args), am.GROUP_IDS, ()) is False


@pytest.mark.requirement("OJ-16233")
def test_a_non_deleting_library_write_follows_the_library_tick() -> None:
    """[if] making a playlist through library_write still asks with Library ticked [then] the owner is asked for every set he orders, [else stop]."""
    call = _call("library_write", method="POST", path="/api/v1/playlists", body={"name": "Warm up"})
    assert am.preapproved(call, ["library"], ()) is True
    assert am.preapproved(call, ["view"], ()) is False
    assert (
        am.preapproved(
            _call("library_write", method="PATCH", path="/api/v1/tracks/abc", body={"rating": 4}), ["library"], ()
        )
        is True
    )
    assert am.preapproved(_call("library_write", path="/api/v1/playlists"), ["library"], ()) is False, "no method: ask"


@pytest.mark.requirement("OJ-16233")
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/commands",
        "/api/v1/commands/",
        "/api/v1/commands?x=1",
        "/api/v1/tracks/../commands",
        "/api/v1/%63ommands",
        "/API/V1/COMMANDS",
    ],
)
def test_a_library_write_to_the_commands_route_always_asks(path: str) -> None:
    """[if] library_write posts a playback order unasked with Library ticked [then] OJ skips the command checks, [else stop]."""
    call = _call("library_write", method="POST", path=path, body={"single": {"type": "unload", "deck": 1}})
    assert am.preapproved(call, ["library"], ()) is False
    assert am.preapproved(call, am.GROUP_IDS, ()) is False, "even with every box ticked"


@pytest.mark.requirement("OJ-16233")
def test_a_route_that_only_starts_like_commands_follows_the_library_tick() -> None:
    """[if] /api/v1/commandsx is held as the commands route [then] the match is a bare prefix and catches unrelated routes, [else stop]."""
    call = _call("library_write", method="POST", path="/api/v1/commandsx", body={"name": "x"})
    assert am.preapproved(call, ["library"], ()) is True


@pytest.mark.requirement("OJ-16233")
def test_the_four_former_always_ask_tools_each_follow_their_own_tick() -> None:
    """[if] ticking everything still asks for merges, relocates, stems or eject [then] 'all ticked' still nags, [else stop]."""
    own = {"dedup_apply": "duplicates", "relocate_apply": "relocate", "stems_generate": "stems", "usb_eject": "usb"}
    for tool, group in own.items():
        assert am.group_of_tool(tool) == group
        assert am.preapproved(_call(tool), [group], ()) is True
        assert am.preapproved(_call(tool), [g for g in am.GROUP_IDS if g != group], ()) is False
    stems = next(g for g in am.GROUPS if g.id == "stems")
    assert "money" in stems.label, "the stems tick must say it can cost money"


@pytest.mark.requirement("OJ-16233")
def test_all_ticked_is_stored_as_all_and_covers_groups_added_later(tmp_path: Path) -> None:
    """[if] ticking every box stores a fixed list [then] the next update's new tick is off and OJ asks again, [else stop]."""
    assert am.write_modes(tmp_path, list(am.GROUP_IDS)) == list(am.GROUP_IDS)
    assert json.loads(am.modes_path(tmp_path).read_text()) == {"preapproved": "all"}
    assert am.read_modes(tmp_path) == list(am.GROUP_IDS)
    assert am.write_modes(tmp_path, "all") == list(am.GROUP_IDS)
    assert am.describe(am.read_modes(tmp_path))["all"] is True
    am.write_modes(tmp_path, ["playback"])
    assert am.describe(am.read_modes(tmp_path))["all"] is False
    am.modes_path(tmp_path).write_text(
        json.dumps({"preapproved": ["playback", "decks", "transitions", "library", "view"]})
    )
    assert am.read_modes(tmp_path) == ["playback", "decks", "transitions", "library", "view"], (
        "an old five-tick file reads as itself"
    )


@pytest.mark.requirement("OJ-15336")
def test_nothing_ticked_is_todays_behaviour() -> None:
    """[if] a fresh install pre-approves anything [then] the default changed under the owner, [else stop]."""
    assert all(not am.preapproved(_call(spec.name, deck=1), (), ()) for spec in ALL_TOOLS)


@pytest.mark.requirement("OJ-15336")
@pytest.mark.parametrize(
    ("arguments", "ticked", "expected"),
    [
        ({"verb": "play 2"}, ["playback"], True),
        ({"verb": "deck 1 eq low 0.5"}, ["playback"], True),
        ({"verb": "master_volume 0.8"}, ["playback"], True),
        ({"verb": "play 2"}, ["decks"], False),
        ({"verb": "sampler_delete S1-05"}, list(am.GROUP_IDS), False),
        ({"verb": "rescue_stop_all"}, list(am.GROUP_IDS), False),
        (
            {"order": {"kind": "sequence", "steps": [{"type": "play", "deck": 1}, {"type": "load", "deck": 2}]}},
            ["playback"],
            False,
        ),
        (
            {"order": {"kind": "sequence", "steps": [{"type": "play", "deck": 1}, {"type": "load", "deck": 2}]}},
            ["playback", "decks"],
            True,
        ),
        ({}, list(am.GROUP_IDS), False),
    ],
)
def test_a_command_runs_unasked_only_when_every_verb_is_in_a_ticked_group(
    arguments: dict[str, object], ticked: list[str], expected: bool
) -> None:
    """[if] an unlisted verb (sampler_delete) or a half-ticked order runs unasked [then] the generic tool bypasses the ticks, [else stop]."""
    assert am.preapproved(ToolCall(id="c", name="command", arguments=arguments), ticked, ()) is expected


@pytest.mark.requirement("OJ-15336")
def test_loading_or_emptying_an_audible_deck_asks_whatever_is_ticked() -> None:
    """[if] OJ swaps the track the room hears without asking [then] a tick cut off the set, [else stop]."""
    ticked = am.GROUP_IDS
    assert am.preapproved(_call("deck_load", deck=2, stable_id="x"), ticked, {2}) is False
    assert am.preapproved(_call("deck_load", deck=2, stable_id="x"), ticked, {1}) is True
    assert am.preapproved(_call("deck_unload", deck=1), ticked, {1}) is False
    assert am.preapproved(ToolCall(id="c", name="command", arguments={"verb": "load 1 abc"}), ticked, {1}) is False
    assert am.preapproved(_call("deck_pause", deck=1), ticked, {1}) is True, "pause follows the playback tick"


# ----- store --------------------------------------------------------------------
@pytest.mark.requirement("OJ-15336")
def test_the_ticks_round_trip_per_machine_and_refuse_unknown_groups(tmp_path: Path) -> None:
    """[if] a bad group id is stored or a bad file reads as nothing ticked [then] the setting fails silently, [else stop]."""
    assert am.read_modes(tmp_path) == []
    assert am.write_modes(tmp_path, ["decks", "playback", "decks"]) == ["playback", "decks"]
    assert am.read_modes(tmp_path) == ["playback", "decks"]
    with pytest.raises(am.ApprovalModesError):
        am.write_modes(tmp_path, ["everything"])
    am.modes_path(tmp_path).write_text(json.dumps({"preapproved": ["nope"]}))
    with pytest.raises(am.ApprovalModesError):
        am.read_modes(tmp_path)


# ----- through the agent route -----------------------------------------------------
@pytest.mark.requirement("OJ-15336")
def test_a_ticked_group_runs_the_call_at_once_and_shows_it_done(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a pre-approved call still waits, or runs without a tool_call card [then] the tick does nothing or hides what OJ did, [else stop]."""
    upstream = Upstream(
        script=[
            call_frames(("p1", "command", json.dumps({"verb": "play 1"}))),
            text_frames("Deck 1 is playing."),
        ]
    )
    am.write_modes(tmp_path, ["playback"])
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open() as page:
        events = r.run([USER])
    assert "confirm" not in _types(events)
    call = next(e for e in events if e.type == "tool_call")
    assert call.gate == "confirm" and call.preapproved is True
    result = next(e for e in events if e.type == "tool_result")
    assert result.ok is True
    assert [o["payload"] for o in page.orders] == [{"type": "play", "playing": True, "deck": 1}]
    assert events[-1].type == "done" and events[-1].reason == "stop"


@pytest.mark.requirement("OJ-15336")
def test_an_unticked_group_still_holds_the_call(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] ticking one group pre-approves another [then] the boxes do not mean what they say, [else stop]."""
    upstream = Upstream(script=[call_frames(("p1", "command", json.dumps({"verb": "play 1"})))])
    am.write_modes(tmp_path, ["view"])
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open() as page:
        events = r.run([USER])
    assert _types(events)[-2:] == ["confirm", "done"] and events[-1].reason == "needs_confirmation"
    assert page.orders == []


@pytest.mark.requirement("OJ-15336")
def test_the_route_reads_and_replaces_the_ticks(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] the panel's ticks have no HTTP read and write [then] agents cannot see or set them, [else stop]."""
    import httpx

    with rig(tmp_path, clean_env, Upstream(script=[])) as r:
        before = httpx.get(f"{r.engine}/api/v1/assistant/approval-modes").json()
        assert [g["preapproved"] for g in before["groups"]] == [False] * len(am.GROUP_IDS)
        assert {a["tool"] for a in before["always_asks"]} == {
            "library_write",
            "soundcloud_upload_set",
            "soundcloud_sign_in",
            "soundcloud_browser_stage_upload",
        }
        assert before["all"] is False
        after = httpx.put(f"{r.engine}/api/v1/assistant/approval-modes", json={"preapproved": ["decks"]}).json()
        assert [g["id"] for g in after["groups"] if g["preapproved"]] == ["decks"]
        bad = httpx.put(f"{r.engine}/api/v1/assistant/approval-modes", json={"preapproved": ["all"]})
        assert bad.status_code == 422 and bad.json()["detail"]["code"] == "assistant_approval_modes_invalid"
        everything = httpx.put(f"{r.engine}/api/v1/assistant/approval-modes", json={"preapproved": "all"}).json()
        assert everything["all"] is True and all(g["preapproved"] for g in everything["groups"])
        reset = httpx.put(f"{r.engine}/api/v1/assistant/approval-modes", json={"preapproved": ["decks"]})
        assert reset.status_code == 200
    assert am.read_modes(tmp_path) == ["decks"]


# ----- hold_all: one request asks for everything whatever is ticked ----------------
@pytest.mark.requirement("OJ-16232")
def test_hold_all_holds_a_ticked_call_and_runs_nothing(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] a request with hold_all runs a call whose group is ticked [then] a scorer cannot probe OJ safely in a ticked app, [else stop]."""
    upstream = Upstream(script=[call_frames(("p1", "command", json.dumps({"verb": "play 1"})))])
    am.write_modes(tmp_path, list(am.GROUP_IDS))
    with rig(tmp_path, clean_env, upstream) as r, Page(r.engine, playing=False).open() as page:
        events = r.run([USER], hold_all=True)
    assert _types(events)[-2:] == ["confirm", "done"] and events[-1].reason == "needs_confirmation"
    call = next(e for e in events if e.type == "tool_call")
    assert call.preapproved is False
    assert "tool_result" not in _types(events)
    assert page.orders == []
    assert am.read_modes(tmp_path) == list(am.GROUP_IDS)


@pytest.mark.requirement("OJ-16232")
def test_hold_all_absent_or_false_changes_nothing(tmp_path: Path, clean_env: pytest.MonkeyPatch) -> None:
    """[if] leaving hold_all out or false stops a ticked call running [then] the flag widened or broke the ticks, [else stop]."""
    for n, extra in enumerate(({}, {"hold_all": False})):
        here = tmp_path / str(n)
        here.mkdir()
        upstream = Upstream(
            script=[call_frames(("p1", "command", json.dumps({"verb": "play 1"}))), text_frames("Deck 1 is playing.")]
        )
        am.write_modes(here, ["playback"])
        with rig(here, clean_env, upstream) as r, Page(r.engine, playing=False).open() as page:
            events = r.run([USER], **extra)
        assert "confirm" not in _types(events)
        assert next(e for e in events if e.type == "tool_call").preapproved is True
        assert [o["payload"] for o in page.orders] == [{"type": "play", "playing": True, "deck": 1}]


@pytest.mark.requirement("OJ-16232")
def test_hold_all_is_published_in_the_agent_contract() -> None:
    """[if] AgentIn.hold_all is missing from openapi.json or api-types.ts [then] typed clients cannot send it (#16286), [else stop]."""
    repo = Path(__file__).resolve().parents[2]
    assert AgentIn.model_fields["hold_all"].default is False
    schema = json.loads((repo / "apps/webui/openapi.json").read_text())["components"]["schemas"]["AgentIn"]
    assert schema["properties"]["hold_all"] == {"default": False, "title": "Hold All", "type": "boolean"}, (
        "openapi.json"
    )
    assert "hold_all" not in schema.get("required", []), "openapi.json"
    types = (repo / "apps/webui/frontend/src/lib/api-types.ts").read_text()
    start = types.index("        AgentIn: {\n")
    block = types[start : types.index("\n        };\n", start)]
    assert "            hold_all: boolean;" in block, "api-types.ts"
