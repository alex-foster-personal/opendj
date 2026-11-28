"""The OJ typed-tool registry: what it collects, and how it refuses a broken module.

[if] the registry admits a duplicate or drops a module [then] the model sees two tools for one name or misses one, [else stop].
"""

from __future__ import annotations

import importlib
import uuid
from pathlib import Path

import pytest

from apps.engine_core.assistant.api import ALL_TOOLS, get_agent_tools
from apps.engine_core.assistant.core_tools import CORE_TOOLS
from apps.engine_core.assistant.machine_tools import MACHINE_TOOLS
from apps.engine_core.assistant.oj_tools import OJ_TOOLS, RegistryError

_TOOL_MODULE = """
from apps.engine_core.assistant.agent_contract import ToolSpec


async def _run(ctx, args):
    return None


TOOLS = (ToolSpec(name={name!r}, description="d", parameters={{"type": "object"}}, gate="read", run=_run),)
"""
_PACKAGE_INIT = """
from apps.engine_core.assistant.oj_tools import collect_tools

COLLECTED = collect_tools(__name__, __path__)
"""


def _package(root: Path, modules: dict[str, str]) -> str:
    """A throwaway tool package under ``root`` whose __init__ collects exactly as oj_tools does."""
    name = f"oj_fake_{uuid.uuid4().hex[:8]}"
    (root / name).mkdir()
    (root / name / "__init__.py").write_text(_PACKAGE_INIT)
    for module, source in modules.items():
        (root / name / f"{module}.py").write_text(source)
    importlib.invalidate_caches()  # the path finder caches root's listing; a package made in the same second is otherwise unseen
    return name


def test_the_agent_route_lists_library_search_and_track_get_with_gate_read() -> None:
    """[if] the agent route's tool list lacks library_search or track_get as read [then] OJ cannot search, [else stop]."""
    gates = {tool.name: tool.gate for tool in get_agent_tools()}
    assert gates["library_search"] == "read"
    assert gates["track_get"] == "read"


def test_tool_names_are_unique_across_core_machine_and_oj_tools() -> None:
    """[if] an OJ tool reuses a core or machine tool name [then] the model gets two tools for one name, [else stop]."""
    names = [tool.name for tool in CORE_TOOLS + MACHINE_TOOLS + OJ_TOOLS]
    assert len(names) == len(set(names)), sorted(name for name in names if names.count(name) > 1)
    # OJ8: ALL_TOOLS wraps play-type tools with the room read-back, so compare names and order.
    assert [tool.name for tool in ALL_TOOLS] == names


def test_two_modules_exporting_one_tool_name_fail_the_import_naming_both(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] two modules export the same tool name [then] importing the package fails naming both modules, [else stop]."""
    monkeypatch.syspath_prepend(str(tmp_path))
    package = _package(tmp_path, {"alpha": _TOOL_MODULE.format(name="dup"), "beta": _TOOL_MODULE.format(name="dup")})
    with pytest.raises(RegistryError) as caught:
        importlib.import_module(package)
    assert f"{package}.alpha" in str(caught.value)
    assert f"{package}.beta" in str(caught.value)


def test_a_module_without_tools_fails_the_import_and_a_helper_module_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a public module exports no TOOLS [then] the import fails naming it, while a _helper module is never read, [else stop]."""
    monkeypatch.syspath_prepend(str(tmp_path))
    good = _package(tmp_path, {"_helpers": "VALUE = 1\n", "alpha": _TOOL_MODULE.format(name="one")})
    assert [tool.name for tool in importlib.import_module(good).COLLECTED] == ["one"]
    broken = _package(tmp_path, {"alpha": _TOOL_MODULE.format(name="one"), "beta": "VALUE = 1\n"})
    with pytest.raises(RegistryError, match=rf"{broken}\.beta must export TOOLS"):
        importlib.import_module(broken)
