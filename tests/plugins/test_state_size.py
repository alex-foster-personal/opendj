"""The state file is never written past the size boot will read back."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from apps.plugins.state import (
    MAX_STATE_BYTES,
    InstalledPlugin,
    PluginState,
    StateFileError,
    load_state,
    save_state,
    write_limit,
)


def _plugin(plugin_id: str, permissions: tuple[str, ...] = ()) -> InstalledPlugin:
    return InstalledPlugin(
        plugin_id=plugin_id,
        version="1.0.0",
        enabled=True,
        source="store:stable",
        installed_at="2026-10-17T00:00:00+00:00",
        granted_permissions=permissions,
    )


def test_a_state_within_the_limit_saves_and_loads(tmp_path: Path) -> None:
    save_state(tmp_path, PluginState(plugins={"demo-plugin": _plugin("demo-plugin")}))
    assert set(load_state(tmp_path).plugins) == {"demo-plugin"}


def test_a_state_past_the_limit_is_refused_and_the_readable_file_stays(tmp_path: Path) -> None:
    save_state(tmp_path, PluginState(plugins={"demo-plugin": _plugin("demo-plugin")}))
    before = (tmp_path / "state.json").read_bytes()
    # A record built past the manifest's bounds (which parsing never lets through) is the backstop's case.
    huge = tuple(f"perm-{i}-" + "x" * 1000 for i in range(5000))
    with pytest.raises(StateFileError, match="past the"):
        save_state(tmp_path, PluginState(plugins={"big-plugin": _plugin("big-plugin", huge)}))
    assert (tmp_path / "state.json").read_bytes() == before
    assert len(before) < MAX_STATE_BYTES
    assert set(load_state(tmp_path).plugins) == {"demo-plugin"}


def _state_with(extra: int, channels: frozenset[str] = frozenset()) -> PluginState:
    # 3000 records of about 1 KiB put the body near 3 MiB; one record of `extra` bytes tunes it to the byte.
    permissions = (*(f"perm-{i}-" + "x" * 1000 for i in range(3000)), "y" * extra)
    return PluginState(plugins={"big-plugin": _plugin("big-plugin", permissions)}, blocklist_channels=channels)


def test_a_state_at_the_write_cap_is_accepted_and_one_byte_more_is_refused(tmp_path: Path) -> None:
    save_state(tmp_path, _state_with(0))
    fill = write_limit(frozenset()) - (tmp_path / "state.json").stat().st_size  # the body grows one byte per tail byte
    save_state(tmp_path, _state_with(fill))
    assert (tmp_path / "state.json").stat().st_size == write_limit(frozenset())
    with pytest.raises(StateFileError, match="past the"):
        save_state(tmp_path, _state_with(fill + 1))
    assert (tmp_path / "state.json").stat().st_size == write_limit(frozenset())


def test_a_full_state_still_leaves_room_to_record_every_channel(tmp_path: Path) -> None:
    """A state at the write cap still takes a newly verified channel and keeps its plugin rows (PR #6522)."""
    save_state(tmp_path, _state_with(0))
    fill = write_limit(frozenset()) - (tmp_path / "state.json").stat().st_size
    full = _state_with(fill)
    save_state(tmp_path, full)
    save_state(tmp_path, replace(full, blocklist_channels=frozenset({"stable", "labs"})))
    loaded = load_state(tmp_path)
    assert loaded.blocklist_channels == frozenset({"stable", "labs"})
    assert set(loaded.plugins) == {"big-plugin"}


def test_only_a_new_channel_may_use_the_headroom(tmp_path: Path) -> None:
    save_state(tmp_path, PluginState(blocklist_channels=frozenset({"stable"})))
    save_state(tmp_path, _state_with(0, frozenset({"stable"})))
    fill = write_limit(frozenset({"stable"})) - (tmp_path / "state.json").stat().st_size
    save_state(tmp_path, _state_with(fill, frozenset({"stable"})))
    with pytest.raises(StateFileError, match="past the"):
        save_state(tmp_path, _state_with(fill + 1, frozenset({"stable"})))
    assert (tmp_path / "state.json").stat().st_size == write_limit(frozenset({"stable"}))


def test_a_fully_recorded_state_takes_an_ordinary_save_up_to_the_read_cap(tmp_path: Path) -> None:
    """Once every channel is recorded, a labs toggle past the headroom is still written (PR #6522)."""
    both = frozenset({"stable", "labs"})
    save_state(tmp_path, PluginState(blocklist_channels=both))
    save_state(tmp_path, _state_with(0, both))
    fill = MAX_STATE_BYTES - (tmp_path / "state.json").stat().st_size
    save_state(tmp_path, _state_with(fill, both))
    assert (tmp_path / "state.json").stat().st_size == MAX_STATE_BYTES
    save_state(tmp_path, replace(_state_with(fill, both), labs_opt_in=True))  # "true" is one byte shorter
    assert (tmp_path / "state.json").stat().st_size == MAX_STATE_BYTES - 1
