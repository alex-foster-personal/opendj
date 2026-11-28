"""Known-controller USB output channel pairs (#11686).

Mirrors apps/webui/frontend/src/lib/player/controller-channel-maps.ts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

NO_CONTROLLER_CHANNEL_MAP_MESSAGE: Final = "no channel map for this device"


@dataclass(frozen=True, slots=True)
class ControllerChannelMapRow:
    device_name_match: re.Pattern[str]
    master_pair: tuple[int, int]
    cue_pair: tuple[int, int]
    source: str


CONTROLLER_CHANNEL_MAPS: Final[tuple[ControllerChannelMapRow, ...]] = (
    ControllerChannelMapRow(
        device_name_match=re.compile("XDJ-AZ", re.IGNORECASE),
        master_pair=(9, 10),
        cue_pair=(7, 8),
        source=(
            "AlphaTheta help 38061110483737 (XDJ-AZ ASIO CH1-CH4); "
            "AlphaTheta help 4409257604761 (XDJ family MASTER and PHONES ASIO "
            "destinations); 10ch master 9-10 / phones 7-8 Pioneer USB convention "
            "(parent #9544)."
        ),
    ),
)


class NoControllerChannelMapError(LookupError):
    def __init__(self, device_name: str) -> None:
        super().__init__(f"{NO_CONTROLLER_CHANNEL_MAP_MESSAGE}: {device_name}")
        self.device_name = device_name


@dataclass(frozen=True, slots=True)
class ControllerChannelMapHit:
    master_pair: tuple[int, int]
    cue_pair: tuple[int, int]
    source: str


def lookup_controller_channel_map(device_name: str) -> ControllerChannelMapHit:
    label = device_name.strip()
    if not label:
        raise NoControllerChannelMapError(device_name)
    for row in CONTROLLER_CHANNEL_MAPS:
        if row.device_name_match.search(label):
            return ControllerChannelMapHit(
                master_pair=row.master_pair,
                cue_pair=row.cue_pair,
                source=row.source,
            )
    raise NoControllerChannelMapError(device_name)
