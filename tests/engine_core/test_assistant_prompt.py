"""OJ's system prompt: it names OJ and maps the tools the turn was given.

Driven through POST /api/v1/assistant/agent with the loopback doubles of
``test_assistant_agent`` (a real engine app and a recorded upstream), so the
assertions read the system message the upstream actually received.

  - if a turn runs with the default tools then the system message starts with
    OJ and names every tool once
  - if the tool list is swapped then the capability map lists only those tools
  - if the prompt is built then the approval and no-false-success sentences
    are still there
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from apps.engine_core.assistant.agent import CAPABILITY_MAP_HEADER, capability_map, system_prompt
from apps.engine_core.assistant.agent_contract import ContextRef, ToolContext, ToolSpec
from apps.engine_core.assistant.api import ALL_TOOLS, MODEL_ENV, get_agent_tools
from apps.engine_core.assistant.upstream import (
    GATEWAY_URL_ENV,
    INSTALL_TOKEN_ENV,
    OPENROUTER_BASE_ENV,
    OPENROUTER_KEY_ENV,
)
from tests.engine_core.test_assistant_agent import USER, Upstream, rig, text_frames

APPROVAL_SENTENCE = "library writes and performance commands are shown to the user, who approves or declines each one."
NO_FALSE_SUCCESS_SENTENCE = (
    "Never say something happened unless a tool result says it did, and say plainly when a tool failed or was declined."
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in (OPENROUTER_KEY_ENV, OPENROUTER_BASE_ENV, GATEWAY_URL_ENV, INSTALL_TOKEN_ENV, MODEL_ENV):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _map_lines(system: str) -> list[str]:
    """The ``- name: ...`` lines under the capability map header, up to the next blank line."""
    section = system.split(CAPABILITY_MAP_HEADER + "\n", 1)[1]
    return section.split("\n\n", 1)[0].splitlines()


def _sent_system(upstream: Upstream) -> str:
    first = upstream.seen[0]["messages"][0]
    assert first["role"] == "system"
    return first["content"]


async def _noop(_ctx: ToolContext, _args: dict[str, Any]) -> Any:
    return {}


def test_the_default_turn_prompt_starts_with_oj_and_names_every_tool_once(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """[if] the prompt hides OJ or skips a default tool [then] the model does not know who it is or what it can do, [else stop]."""
    upstream = Upstream(script=[text_frames("Hi, OJ here.")])
    with rig(tmp_path, clean_env, upstream) as r:
        r.run([USER])
    system = _sent_system(upstream)
    assert system.startswith("OJ")
    lines = _map_lines(system)
    assert len(lines) == len(ALL_TOOLS)
    for spec in ALL_TOOLS:
        assert sum(line.startswith(f"- {spec.name}: ") for line in lines) == 1, spec.name


def test_a_swapped_tool_list_is_the_only_thing_the_capability_map_lists(
    tmp_path: Path, clean_env: pytest.MonkeyPatch
) -> None:
    """[if] the map is a fixed list [then] a new typed tool never reaches the prompt without an edit, [else stop]."""
    only = ToolSpec(
        name="playlist_build",
        description="Build a playlist from a seed track.\nOrders by key and BPM. The user approves each call.",
        parameters={"type": "object"},
        gate="confirm",
        run=_noop,
    )
    upstream = Upstream(script=[text_frames("ok")])
    with rig(tmp_path, clean_env, upstream) as r:
        r.app.dependency_overrides[get_agent_tools] = lambda: (only,)
        r.run([USER])
    assert _map_lines(_sent_system(upstream)) == ["- playlist_build: Build a playlist from a seed track."]
    assert capability_map([only]) == f"{CAPABILITY_MAP_HEADER}\n- playlist_build: Build a playlist from a seed track."


def test_the_first_sentence_keeps_an_eg_path_whole() -> None:
    """[if] e.g. ends a sentence [then] library_read is described as half a clause, [else stop]."""
    by_name = {line.split(":", 1)[0]: line for line in capability_map(ALL_TOOLS).splitlines()[1:]}
    assert "/api/v1/playlists." in by_name["- library_read"]
    assert by_name["- app_state"].endswith("toasts.")


def test_the_built_prompt_keeps_the_approval_and_no_false_success_sentences() -> None:
    """[if] a rewrite drops the safety sentences [then] OJ may claim writes it never ran, [else stop]."""
    chip = [ContextRef(kind="playlist", id="p9", label="Friday warmup")]
    for prompt in (system_prompt([], ()), system_prompt([], ALL_TOOLS), system_prompt(chip, ALL_TOOLS)):
        assert APPROVAL_SENTENCE in prompt
        assert NO_FALSE_SUCCESS_SENTENCE in prompt
        assert "You act only through the tools you are given" in prompt


@pytest.mark.requirement("OJ-16260")
def test_the_prompt_forbids_raw_errors_and_ids_in_replies() -> None:
    """[if] OJ may paste error JSON or track ids into a reply [then] he reads 422 bodies and hashes, [else stop]."""
    from apps.engine_core.assistant.agent import AGENT_SYSTEM_PROMPT

    assert PLAIN_WORDS_SENTENCE in AGENT_SYSTEM_PROMPT


PLAIN_WORDS_SENTENCE = (
    "Say what happened in plain words: never paste raw error text, JSON, HTTP status codes, "
    "or the ids of tracks, playlists or sets into a reply; name a track by its title and artist."
)
