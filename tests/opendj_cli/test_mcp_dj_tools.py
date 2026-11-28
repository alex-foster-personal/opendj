"""AGENT-29: the AutoDJ tools over real stdio MCP, against a real test engine."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from apps.autodj.plan import EXTRA_MAX_DEPTH
from tests.opendj_cli import mcp_support
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)
from tests.opendj_cli.mcp_support import tool_payload

DJ_TOOLS = {
    "get_mix_state",
    "get_track_profile",
    "get_mix_windows",
    "score_pair",
    "suggest_next",
    "list_verbs",
    "list_transition_styles",
    "propose_transition",
    "validate_plan",
    "show_plan",
    "schedule_plan",
    "amend_plan",
    "plan_set",
    "show_set",
    "schedule_set_next",
}


def _texts(result: Any) -> list[str]:
    return [block.text for block in result.content if block.type == "text"]


@pytest.mark.requirement("AGENT-29")
def test_dj_tools_are_listed_with_annotations(tmp_path: Path) -> None:
    """[if] tools/list runs [then] every AutoDJ tool is listed with its hints, [else stop]."""
    env = mcp_support.naive_home_env(tmp_path)

    async def _list() -> list[Any]:
        async with mcp_support.session(mcp_support.stdio_params(None, env=env)) as session:
            return (await session.list_tools()).tools

    by_name = {tool.name: tool.annotations for tool in asyncio.run(_list())}
    assert set(by_name) >= DJ_TOOLS
    for name in DJ_TOOLS - {"schedule_plan", "amend_plan", "schedule_set_next"}:
        assert by_name[name].read_only_hint is True, name
    assert by_name["schedule_plan"].destructive_hint is True
    assert by_name["schedule_set_next"].destructive_hint is True
    assert by_name["amend_plan"].read_only_hint is False


@pytest.mark.requirement("AGENT-29")
def test_catalogs_answer_without_an_engine_and_live_tools_say_why_not(tmp_path: Path) -> None:
    """[if] no engine runs [then] catalogs answer, live tools are engine_not_running, [else stop]."""
    env = mcp_support.naive_home_env(tmp_path)

    def _call(tool: str, arguments: dict[str, Any]) -> Any:
        return asyncio.run(mcp_support.call_tool_async(None, tool, arguments, env=env))

    styles = tool_payload(_call("list_transition_styles", {}))
    assert {row["name"] for row in styles["styles"]} >= {"cut", "bass_swap_blend", "long_blend"}
    verbs = tool_payload(_call("list_verbs", {}))
    assert any(row.get("rampable") for row in verbs["verbs"])
    for tool, arguments in (
        ("get_mix_state", {}),
        ("get_track_profile", {"stable_id": "trk-a"}),
        ("propose_transition", {"in_stable_id": "trk-a"}),
        ("amend_plan", {"plan_id": "plan-x", "action": "abort"}),
    ):
        result = _call(tool, arguments)
        assert result.is_error is True, tool
        assert any("engine_not_running" in text for text in _texts(result)), (tool, _texts(result))


@pytest.mark.requirement("AGENT-29")
def test_get_mix_state_reads_the_live_mirror(engine: Engine) -> None:
    """[if] the page is open [then] get_mix_state answers per deck from the mirror, [else stop]."""
    engine.page().start()
    result = asyncio.run(mcp_support.call_tool_async(engine.lock_path, "get_mix_state", {}))
    assert result.is_error is False, _texts(result)
    state = tool_payload(result)
    assert set(state["decks"]) >= {"1", "2"}
    assert "agent_plan" in state


@pytest.mark.requirement("AGENT-29")
def test_amend_plan_travels_the_bus_and_reports_the_page_refusal(engine: Engine) -> None:
    """[if] amend_plan names an unknown plan [then] isError says amend_refused, [else stop]."""
    page = engine.page()
    page.start()
    result = asyncio.run(
        mcp_support.call_tool_async(engine.lock_path, "amend_plan", {"plan_id": "plan-x", "action": "abort"})
    )
    assert result.is_error is True
    assert any("amend_refused" in text for text in _texts(result)), _texts(result)
    assert any(order["kind"] == "plan_amend" for order in page.orders)


_SCORE = """transition cut
out D1 trk-out from 113 for 4
in  D2 trk-in from 1 for 4
@4 D2 play
@4 D2 fader 1
@4 D1 stop
"""


@pytest.mark.requirement("AGENT-26")
def test_show_plan_turns_a_score_into_json_and_a_grid_offline(tmp_path: Path) -> None:
    """[if] show_plan gets a score offline [then] it answers, and a bad one is plan_invalid, [else stop]."""
    env = mcp_support.naive_home_env(tmp_path)

    def _call(arguments: dict[str, Any]) -> Any:
        return asyncio.run(mcp_support.call_tool_async(None, "show_plan", arguments, env=env))

    as_json = tool_payload(_call({"plan": _SCORE, "view": "json"}))
    assert as_json["plan"]["style"] == "cut"
    assert {"at_bar": 4.0, "deck": 1, "do": "stop"} in as_json["plan"]["events"]
    grid = tool_payload(_call({"plan": as_json["plan"], "view": "grid"}))["grid"]
    assert "D2 deck" in grid and "play" in grid
    score = tool_payload(_call({"plan": as_json["plan"]}))["score"]
    assert score.startswith("transition cut\n") and "@4       D1 stop" in score
    bad = _call({"plan": _SCORE.replace("D1 stop", "D9 stop")})
    assert bad.is_error is True
    assert any("plan_invalid" in text and "line 6" in text for text in _texts(bad)), _texts(bad)
    # The JSON view keeps extension keys (extra lines), so JSON -> score -> JSON loses nothing.
    with_extra = tool_payload(_call({"plan": {**as_json["plan"], "seed": 7}, "view": "json"}))
    assert with_extra["plan"]["seed"] == 7 and with_extra["plan"]["events"] == as_json["plan"]["events"]
    assert "seed" not in as_json["plan"]
    # A window too wide to draw is a plan_invalid tool error, not an allocation.
    wide = {**as_json["plan"], "out": {**as_json["plan"]["out"], "window": {"start_bar": 1, "bars": 10**9}}}
    too_wide = _call({"plan": wide, "view": "grid"})
    assert too_wide.is_error is True
    assert any("plan_invalid" in text and "more than" in text for text in _texts(too_wide)), _texts(too_wide)
    # A window too wide to read back as a score is plan_invalid too, never a score that will not parse.
    huge = {**as_json["plan"], "out": {**as_json["plan"]["out"], "window": {"start_bar": 1, "bars": 10**30}}}
    unreadable = _call({"plan": huge, "view": "score"})
    assert unreadable.is_error is True
    assert any("plan_invalid" in text and "30 digits" in text for text in _texts(unreadable)), _texts(unreadable)
    deep = _call({"plan": '{"events": ' + "[" * 100_000 + "]" * 100_000 + "}"})
    assert any("plan_invalid" in text and "nested too deeply" in text for text in _texts(deep)), _texts(deep)
    # A plan nested deeply enough to exhaust the JSON parser is plan_invalid, not an internal failure.
    deep_parser = '{"plan": ' + "[" * 5000 + "]" * 5000 + "}"
    too_deep = _call({"plan": deep_parser, "view": "json"})
    assert too_deep.is_error is True
    assert any("plan_invalid" in text and "not JSON" in text for text in _texts(too_deep)), _texts(too_deep)
    # An extension nested past EXTRA_MAX_DEPTH is refused where the plan is parsed, so no later encoder meets it.
    def _nested(depth: int) -> Any:
        value: Any = 0
        for _ in range(depth):
            value = [value]
        return value

    as_text = json.dumps({**as_json["plan"], "seed": _nested(EXTRA_MAX_DEPTH + 1)})  # sent as JSON text, as an agent does
    wrapped_too_deep = _call({"plan": as_text, "view": "json"})
    assert wrapped_too_deep.is_error is True
    assert any("plan_invalid" in text and "nested too deeply" in text for text in _texts(wrapped_too_deep)), _texts(wrapped_too_deep)


def test_the_catalog_and_schedule_contracts_name_every_field_they_ship() -> None:
    """Sol P1 #7595: [if] a style catalog row or a schedule result ships a field [then] the MCP tool description and
    the CLI README name it, so no field is a one-sided API change."""
    import inspect

    from apps.autodj.styles import list_styles
    from apps.opendj_cli import mcp_dj_tools

    source = inspect.getsource(mcp_dj_tools)
    catalog_doc = source[source.index("def list_transition_styles") : source.index("def propose_transition")]
    readme = (Path(mcp_dj_tools.__file__).parent / "README.md").read_text()
    catalog_row = next(line for line in readme.splitlines() if line.startswith("| `list_transition_styles`"))
    for key in ("params", "spotify"):
        assert key in catalog_doc and key in catalog_row, key
    assert set(list_styles()[0]) >= {"params", "spotify"}
    schedule_doc = source[source.index("def schedule_plan") : source.index("def amend_plan")]
    schedule_row = next(line for line in readme.splitlines() if line.startswith("| `schedule_plan`"))
    assert "notes" in schedule_doc and "notes" in schedule_row


_SET = _SCORE.replace("transition cut", 'set "two cuts"\n\ntransition cut', 1) + """
transition cut
out D2 trk-in from 9 for 4
in  D1 trk-next from 1 for 4
@4 D1 play
@4 D1 fader 1
@4 D2 stop
"""


@pytest.mark.requirement("AGENT-27")
def test_show_set_reads_a_set_score_offline(tmp_path: Path) -> None:
    """[if] show_set gets a set score offline [then] it answers; a bad chain is plan_invalid, [else stop]."""
    env = mcp_support.naive_home_env(tmp_path)

    def _call(arguments: dict[str, Any]) -> Any:
        return asyncio.run(mcp_support.call_tool_async(None, "show_set", arguments, env=env))

    as_json = tool_payload(_call({"set_plan": _SET, "view": "json"}))["set"]
    assert as_json["set"] == "two cuts"
    assert [row["track"] for row in as_json["tracks"]] == ["trk-out", "trk-in", "trk-next"]
    grids = tool_payload(_call({"set_plan": as_json, "view": "grid"}))["grids"]
    assert len(grids) == 2 and all("deck" in grid for grid in grids)
    assert tool_payload(_call({"set_plan": as_json}))["score"].startswith("set \"two cuts\"\n")
    # A last transition too wide to draw is a plan_invalid tool error, like show_plan's.
    wide = json.loads(json.dumps(as_json))
    for side in ("out", "in"):
        wide["transitions"][-1][side]["window"]["bars"] = 10**9
    too_wide = _call({"set_plan": wide, "view": "grid"})
    assert too_wide.is_error is True
    assert any("plan_invalid" in text and "more than" in text for text in _texts(too_wide)), _texts(too_wide)
    # So is one too wide to read back as a set score.
    wide["transitions"][-1]["in"]["window"]["bars"] = 10**30
    unreadable = _call({"set_plan": wide, "view": "score"})
    assert unreadable.is_error is True
    assert any("plan_invalid" in text and "30 digits" in text for text in _texts(unreadable)), _texts(unreadable)
    broken = _call({"set_plan": _SET.replace("out D2 trk-in from 9", "out D2 trk-other from 9")})
    assert broken.is_error is True
    assert any("plan_invalid" in text and "mixes out of D2 trk-other" in text for text in _texts(broken)), _texts(broken)


@pytest.mark.requirement("AGENT-27")
def test_schedule_set_next_reads_the_real_mirror_route(engine: Engine) -> None:
    """[if] the mirror holds a plan [then] schedule_set_next waits, or is mirror_invalid, [else stop]."""
    page = engine.page()
    page.start()

    def _next() -> Any:
        return asyncio.run(mcp_support.call_tool_async(engine.lock_path, "schedule_set_next", {"set_plan": _SET}))

    def _publish(agent_plan: Any) -> None:
        baseline = page.publishes_started()
        page.mirror["agent_plan"] = agent_plan
        page.wait_for_publish_after(baseline, "the page publishing its agent_plan")

    _publish({"id": "plan-live", "status": "running"})
    waiting = _next()
    assert waiting.is_error is False, _texts(waiting)
    assert tool_payload(waiting)["scheduled"] is False and not page.plans
    malformed_plans: list[dict[str, Any]] = [{"status": "armed"}, {"status": []}]
    for malformed in malformed_plans:
        _publish(malformed)
        refused = _next()
        assert refused.is_error is True
        assert any("mirror_invalid" in text and "agent_plan" in text for text in _texts(refused)), _texts(refused)
    assert not any(order["kind"] == "plan" for order in page.orders)


@pytest.mark.requirement("AGENT-27")
@pytest.mark.parametrize("first_deck", [True, 2.0, "2"])
def test_plan_set_first_deck_is_a_strict_integer(tmp_path: Path, first_deck: Any) -> None:
    """[if] plan_set gets first_deck true, 2.0 or "2" [then] it is refused before any call, [else stop]."""
    env = mcp_support.naive_home_env(tmp_path)

    def _call(deck: Any) -> Any:
        arguments = {"stable_ids": ["trk-a", "trk-b"], "first_deck": deck}
        return asyncio.run(mcp_support.call_tool_async(None, "plan_set", arguments, env=env))

    refused = _call(first_deck)
    assert refused.is_error is True
    assert any("first_deck" in text and "valid integer" in text for text in _texts(refused)), _texts(refused)
    # Control: an integer deck passes validation and reaches the engine (none runs here).
    reached = _call(2)
    assert reached.is_error is True and any("engine_not_running" in text for text in _texts(reached)), _texts(reached)
