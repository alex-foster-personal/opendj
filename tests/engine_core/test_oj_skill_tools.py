"""OJ's side of skills: the tools, the prompt blocks, the skills place and the built-in skills.

Tools run against a real engine on loopback (oj_tool_rig) with the skills routes mounted; no model, no mocks.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from apps.engine_core.assistant import skills as sk
from apps.engine_core.assistant import skills_format
from apps.engine_core.assistant.agent import NOTEBOOK_PROMPT, SKILLS_PROMPT, system_prompt
from apps.engine_core.assistant.agent_contract import ToolFailure
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.engine_core.assistant.approval_modes import GROUPS, group_of_tool
from apps.engine_core.assistant.oj_tools.buttons import check_button
from apps.engine_core.assistant.skills_api import router as skills_router
from apps.opendj_cli.verbs import parse_invocation
from tests.engine_core.oj_tool_rig import OjRig, oj_rig

REQ = "OJ-16816"
SKILL_TOOLS = ("skill_read", "skill_offer", "skill_save", "skill_delete", "skill_restore")
STARTERS = (
    "write-a-skill",
    "build-a-set",
    "play-a-set-and-watch-it",
    "retime-a-transition-for-a-long-track",
    "pick-next-track-by-energy",
    "tidy-new-downloads",
)
DESC = "Use when the DJ asks OJ to warm up the room before the headliner"
BODY = "1. Read the decks with `app_state`.\n2. Pick a slow track.\n3. Load it with `deck_load`.\n"


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[OjRig]:
    with oj_rig(tmp_path, extra_routers=[skills_router]) as running:
        yield running


def _known_tools() -> frozenset[str]:
    return frozenset(spec.name for spec in ALL_TOOLS)


# ----- built-in skills ------------------------------------------------------------
@pytest.mark.requirement(REQ)
def test_every_starter_ships_and_passes_lint_with_real_tool_names(tmp_path: Path) -> None:
    """[if] a built-in is missing, over the limits, or names a tool OJ does not have [then] the examples teach bad skills, [else stop]."""
    store = sk.SkillStore(tmp_path, known_tools=_known_tools())
    rows = {row["name"]: row for row in store.list_all()}
    assert set(STARTERS) <= rows.keys()
    for name in STARTERS:
        assert rows[name]["source"] == "builtin"
        assert rows[name]["lint"] == [], (name, rows[name]["lint"])
    lines = [len(store.get(name)["body"].splitlines()) for name in STARTERS]
    assert statistics.median(lines) <= 15 and max(lines) <= skills_format.CLEAN_LINES
    assert sum(1 for name in STARTERS if rows[name]["uses"]) >= 2
    assert "play-a-set-and-watch-it" in rows["build-a-set"]["uses"]


@pytest.mark.requirement(REQ)
def test_starters_are_written_in_the_editors_own_markdown_style(tmp_path: Path) -> None:
    """[if] a built-in uses a style the editor rewrites (CR, * bullets, tabs, a gap in a list) [then] it changes when opened, [else stop]."""
    store = sk.SkillStore(tmp_path)
    for name in STARTERS:
        raw = store.get(name)["raw"]
        assert "\r" not in raw and "\t" not in raw and raw.endswith("\n") and not raw.endswith("\n\n"), name
        body_lines = store.get(name)["body"].splitlines()
        assert not any(line.lstrip().startswith("* ") for line in body_lines), name
        numbered = [i for i, line in enumerate(body_lines) if line[:1].isdigit()]
        assert numbered == list(range(numbered[0], numbered[-1] + 1)), f"{name}: a blank line inside its list"


@pytest.mark.requirement(REQ)
def test_build_a_set_makes_the_set_and_writes_its_notes_in_fixed_steps(tmp_path: Path) -> None:
    """[if] build-a-set does not build the Set and write its notes in numbered steps [then] the default is not the one asked for, [else stop]."""
    body = sk.SkillStore(tmp_path).get("build-a-set")["body"]
    steps = [line for line in body.splitlines() if line[:2] in {f"{n}." for n in range(1, 10)}]
    assert len(steps) >= 3
    assert "`set_build`" in body and "`set_notes_write`" in body


# ----- tools --------------------------------------------------------------------
@pytest.mark.requirement(REQ)
def test_skill_tools_never_wait_for_approval_and_add_no_group() -> None:
    """[if] a skill save asks for approval or sits in an approval group [then] saving a skill waits on a tick, [else stop]."""
    names = {spec.name: spec for spec in ALL_TOOLS}
    for name in SKILL_TOOLS:
        assert names[name].gate == "read"
        assert group_of_tool(name) is None
    assert not any(set(SKILL_TOOLS) & group.tools for group in GROUPS)


@pytest.mark.requirement(REQ)
def test_save_answers_open_and_undo_and_undo_really_undoes(rig: OjRig) -> None:
    """[if] a save by OJ cannot be opened or undone from its buttons [then] saving without asking is not safe, [else stop]."""
    first = rig.run_tool(
        "skill_save", {"name": "warm-the-room", "description": DESC, "body": BODY, "reason": "he said always"}
    )
    assert first["created"] is True
    labels = [button["label"] for button in first["buttons"]]
    assert labels == ["Open in editor", "Undo"]
    for button in first["buttons"]:
        check_button(button)
    assert first["buttons"][0]["place"] == {"place": "skills", "skill": "warm-the-room"}
    assert first["buttons"][1]["tool"] == "skill_delete"

    second = rig.run_tool(
        "skill_save",
        {"name": "warm-the-room", "description": DESC, "body": BODY + "4. Wait.\n", "reason": "he corrected it"},
    )
    undo = second["buttons"][1]
    assert (second["created"], undo["tool"], undo["arguments"]) == (
        False,
        "skill_restore",
        {"name": "warm-the-room", "version": 1},
    )
    rig.run_tool(undo["tool"], undo["arguments"])
    assert rig.run_tool("skill_read", {"name": "warm-the-room"})["body"] == BODY

    gone = rig.run_tool("skill_delete", {"name": "warm-the-room"})
    assert gone["buttons"][0]["tool"] == "skill_restore"
    rig.run_tool("skill_restore", {"name": "warm-the-room"})
    assert rig.run_tool("skill_read", {"name": "warm-the-room"})["body"] == BODY


@pytest.mark.requirement(REQ)
def test_an_offer_saves_nothing_and_its_save_button_carries_the_draft(rig: OjRig) -> None:
    """[if] an offer saves, or its Save as skill press lacks the draft [then] offering is either unsafe or broken, [else stop]."""
    offer = rig.run_tool(
        "skill_offer", {"name": "warm-the-room", "description": DESC, "body": BODY, "reason": "always"}
    )
    save, not_now = offer["buttons"]
    for button in offer["buttons"]:
        check_button(button)
    assert (save["label"], save["tool"], not_now["label"], not_now["tool"]) == (
        "Save as skill",
        "skill_save",
        "Not now",
        "memory_add",
    )
    assert save["arguments"]["body"] == BODY
    names = [row["name"] for row in httpx.get(f"{rig.base_url}/api/v1/assistant/skills").json()["skills"]]
    assert "warm-the-room" not in names
    rig.run_tool(save["tool"], save["arguments"])
    assert (
        rig.run_tool("skill_offer", {"name": "warm-the-room", "description": DESC, "body": BODY, "reason": "x"})[
            "buttons"
        ][0]["label"]
        == "Update skill"
    )
    with pytest.raises(ToolFailure):
        rig.run_tool("skill_offer", {"name": "Bad Name", "description": DESC, "body": BODY, "reason": "x"})


@pytest.mark.requirement(REQ)
def test_saving_over_a_builtin_is_undone_by_reset(rig: OjRig) -> None:
    """[if] Undo after OJ changed a built-in leaves the change [then] a built-in is lost to one bad save, [else stop]."""
    saved = rig.run_tool("skill_save", {"name": "build-a-set", "description": DESC, "body": BODY, "reason": "x"})
    assert saved["created"] is False and saved["buttons"][1]["tool"] == "skill_delete"
    rig.run_tool("skill_delete", {"name": "build-a-set"})
    assert "`set_build`" in rig.run_tool("skill_read", {"name": "build-a-set"})["body"]


@pytest.mark.requirement(REQ)
def test_ojs_save_over_sixty_lines_is_refused(rig: OjRig) -> None:
    """[if] skill_save by OJ over 60 lines succeeds [then] broken, [else stop]."""
    long_body = "".join(f"{n}. step\n" for n in range(1, 63))
    with pytest.raises(ToolFailure):
        rig.run_tool("skill_save", {"name": "too-long", "description": DESC, "body": long_body, "reason": "x"})


@pytest.mark.requirement(REQ)
def test_skill_read_counts_a_use_and_follows_links(rig: OjRig) -> None:
    """[if] OJ's read is not counted or does not show the links [then] the index cannot rank skills, [else stop]."""
    read = rig.run_tool("skill_read", {"name": "build-a-set"})
    assert read["uses"] == ["play-a-set-and-watch-it"] and read["source"] == "builtin"
    shown = httpx.get(f"{rig.base_url}/api/v1/assistant/skills/build-a-set").json()
    assert shown["use_count"] == 1


# ----- prompt -------------------------------------------------------------------
@pytest.mark.requirement(REQ)
def test_the_offer_rule_rides_only_with_skill_save_and_stays_small() -> None:
    """[if] the offer rule rides a turn with no skill_save, or passes 600 chars [then] it costs every turn, [else stop]."""
    assert len(SKILLS_PROMPT) <= 600
    assert SKILLS_PROMPT in system_prompt([], ALL_TOOLS)
    without = [spec for spec in ALL_TOOLS if spec.name not in SKILL_TOOLS]
    assert SKILLS_PROMPT not in system_prompt([], without, skills="Your skills ...")
    assert "Your skills ..." not in system_prompt([], without, skills="Your skills ...")
    assert NOTEBOOK_PROMPT in system_prompt([], ALL_TOOLS)


@pytest.mark.requirement(REQ)
def test_the_index_rides_with_skill_read_under_the_cap_with_sixty_skills(tmp_path: Path) -> None:
    """[if] the prompt index exceeds 1,500 chars with 60 skills present [then] broken, [else stop]."""
    store = sk.SkillStore(tmp_path)
    for n in range(54):
        store.save(f"warm-up-job-number-{n:02d}", description=f"Use when job {n} " + "x" * 100, body=BODY)
    block = sk.index_prompt(store)
    assert len(store.list_all()) == 60
    assert len(block) <= sk.INDEX_CAP
    assert block.startswith(sk.INDEX_HEADER)
    assert block in system_prompt([], ALL_TOOLS, skills=block)


# ----- the skills place ---------------------------------------------------------
@pytest.mark.requirement(REQ)
def test_view_open_takes_him_to_the_editor_on_a_skill(rig: OjRig) -> None:
    """[if] 'show me that skill' cannot open the editor, or opens it on a skill that does not exist [then] broken, [else stop]."""
    assert rig.run_tool("view_open", {"place": "skills", "skill": "build-a-set"}) == {
        "place": {"place": "skills", "skill": "build-a-set"},
        "jumped": True,
    }
    assert rig.run_tool("view_open", {"place": "skills"}) == {"place": {"place": "skills"}, "jumped": True}
    with pytest.raises(ToolFailure):
        rig.run_tool("view_open", {"place": "skills", "skill": "no-such-skill"})
    with pytest.raises(ToolFailure):
        rig.run_tool("view_open", {"place": "skills", "mode": "library"})
    assert parse_invocation(["view_open", "place=skills", "skill=build-a-set"]).command == {
        "type": "view_open",
        "place": "skills",
        "skill": "build-a-set",
    }
