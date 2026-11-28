"""Known-controller channel map lookup (#11686)."""

from __future__ import annotations

import pytest

from apps.webui.server.controller_channel_maps import (
    NO_CONTROLLER_CHANNEL_MAP_MESSAGE,
    NoControllerChannelMapError,
    lookup_controller_channel_map,
)


@pytest.mark.requirement("CUEOUT-15090")
def test_xdj_az_fixture_resolves_to_documented_master_and_cue_pairs() -> None:
    """[if] XDJ-AZ fixture name matches [then] master 9/10 and cue 7/8, [else stop]."""
    for name in ("XDJ-AZ", "AlphaTheta XDJ-AZ ASIO"):
        hit = lookup_controller_channel_map(name)
        assert hit.master_pair == (9, 10)
        assert hit.cue_pair == (7, 8)
        assert hit.master_pair != hit.cue_pair
        assert "38061110483737" in hit.source


@pytest.mark.requirement("CUEOUT-15090")
def test_unknown_device_fails_loud_without_inventing_channels() -> None:
    """[if] device name is absent from table [then] explicit no map error, [else stop]."""
    with pytest.raises(NoControllerChannelMapError) as exc:
        lookup_controller_channel_map("NoSuch Controller")
    assert NO_CONTROLLER_CHANNEL_MAP_MESSAGE in str(exc.value)


@pytest.mark.requirement("CUEOUT-15090")
def test_master_and_cue_pairs_never_collide_on_xdj_az_row() -> None:
    """[if] XDJ-AZ row is read [then] master and cue pairs differ, [else stop]."""
    hit = lookup_controller_channel_map("XDJ-AZ")
    assert hit.master_pair != hit.cue_pair
