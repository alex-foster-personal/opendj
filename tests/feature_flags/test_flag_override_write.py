"""Issue 15163: one agent-writable feature flag override (HTTP, CLI, MCP twin).

[if] an agent cannot set one validated override with a next_start answer [then] fail, [else stop].

-Claude
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.feature_flags import load_flags
from apps.feature_flags.http import flags_router
from apps.feature_flags.persistence import FlagWriteRefused, read_overrides, write_override
from apps.feature_flags.profiles import BUILD_PROFILE_ENV, STORE_PROFILE, profile_path
from apps.opendj_cli.flags_cli import set_request
from apps.opendj_cli.mcp_server import create_server
from tests.feature_flags.support import TEST_DEFS, clear_flag_selection_env, write_flags_file

pytestmark = [pytest.mark.requirement("FLAG-15213")]

DECLARED = frozenset(definition.flag_id for definition in TEST_DEFS)
OFF = "example.off_by_default"


@pytest.fixture(autouse=True)
def _no_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_flag_selection_env(monkeypatch)


def test_unknown_flag_id_is_refused_and_file_untouched(tmp_path: Path) -> None:
    """[if] an undeclared flag id is written [then] the next start refuses the file, [else stop]."""
    path = tmp_path / "feature-flags.json"
    with pytest.raises(FlagWriteRefused, match="unknown flag"):
        write_override(path, DECLARED, "no.such.flag", True)
    assert not path.exists()


@pytest.mark.parametrize("value", ["true", 1, 0, "yes"])
def test_non_boolean_value_is_refused(tmp_path: Path, value: object) -> None:
    """[if] a non-boolean value is stored [then] the reader must guess on or off, [else stop]."""
    with pytest.raises(FlagWriteRefused, match="true, false or null"):
        write_override(tmp_path / "feature-flags.json", DECLARED, OFF, value)


def test_valid_set_round_trips_through_read_overrides(tmp_path: Path) -> None:
    """[if] a valid set does not round-trip through read_overrides [then] the agent set nothing, [else stop]."""
    path = tmp_path / "feature-flags.json"
    result = write_override(path, DECLARED, OFF, True)
    assert result == {"flag_id": OFF, "override": True, "path": str(path), "applies": "next_start"}
    assert read_overrides(path, DECLARED) == {OFF: True}
    assert load_flags(tmp_path, defs=TEST_DEFS).state(OFF).enabled is True


def test_null_removes_override_and_keeps_others(tmp_path: Path) -> None:
    """[if] null does not remove only that override [then] default cannot be restored, [else stop]."""
    path = write_flags_file(tmp_path, {OFF: True, "example.on_by_default": False})
    result = write_override(path, DECLARED, OFF, None)
    assert result["override"] is None
    assert read_overrides(path, DECLARED) == {"example.on_by_default": False}
    assert load_flags(tmp_path, defs=TEST_DEFS).state(OFF).overridden is False


def test_store_profile_refuses_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a store profile accepts an override [then] a store build can be re-enabled, [else stop]."""
    monkeypatch.setenv(BUILD_PROFILE_ENV, STORE_PROFILE)
    shipped = profile_path(STORE_PROFILE)
    assert shipped is not None
    before = shipped.read_bytes()
    with pytest.raises(FlagWriteRefused, match="appstore"):
        write_override(shipped, frozenset({"usb.export"}), "usb.export", True)
    assert shipped.read_bytes() == before


def _client(data_dir: Path) -> TestClient:
    app = FastAPI()
    app.include_router(flags_router, prefix="/api/v1")
    app.state.feature_flags = load_flags(data_dir)
    return TestClient(app)


def test_http_put_sets_then_clears_and_says_next_start(tmp_path: Path) -> None:
    """[if] the PUT answer omits next_start or does not write [then] agents misread the effect, [else stop]."""
    client = _client(tmp_path)
    response = client.put("/api/v1/flags/usb.export", json={"value": False})
    assert response.status_code == 200, response.text
    assert response.json()["applies"] == "next_start"
    assert json.loads((tmp_path / "feature-flags.json").read_text()) == {"usb.export": False}
    cleared = client.put("/api/v1/flags/usb.export", json={"value": None})
    assert cleared.json()["override"] is None


def test_http_put_refuses_unknown_and_non_boolean(tmp_path: Path) -> None:
    """[if] the PUT route accepts an unknown id or a string [then] validation is bypassed, [else stop]."""
    client = _client(tmp_path)
    assert client.put("/api/v1/flags/no.such.flag", json={"value": True}).status_code == 409
    assert client.put("/api/v1/flags/usb.export", json={"value": "true"}).status_code == 422


def test_http_put_refused_on_store_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the PUT route writes under the store profile [then] the store refusal is bypassed, [else stop]."""
    monkeypatch.setenv(BUILD_PROFILE_ENV, STORE_PROFILE)
    response = _client(tmp_path).put("/api/v1/flags/usb.export", json={"value": True})
    assert response.status_code == 409
    assert "appstore" in response.json()["detail"]


def test_cli_set_maps_default_to_null() -> None:
    """[if] the CLI maps default to anything but null [then] the override is not removed, [else stop]."""
    assert set_request(OFF, "default") == (f"/api/v1/flags/{OFF}", '{"value": null}')
    assert set_request(OFF, "true") == (f"/api/v1/flags/{OFF}", '{"value": true}')
    assert set_request(OFF, "on") is None


def test_mcp_server_lists_the_flag_tools() -> None:
    """[if] the MCP server lacks the flag tools [then] MCP agents have no parity, [else stop]."""
    tools = {tool.name: tool for tool in asyncio.run(create_server().list_tools())}
    assert "feature_flags_get" in tools
    assert "next" in (tools["feature_flag_set"].description or "").lower()
