"""Engine event bus seam -- the ONE publish surface for engine events.

Pre-defined contract so parallel builders can wire emit points before the
chassis lands. The chassis registers the live WS hub via set_hub() at
startup. With no hub registered (legacy ``python -m apps.webui.server``
boots, unit tests without the chassis), publish() delivers to nobody by
DESIGN: no WS server means no consumers, so no delivery is the correct
semantics for that process, not a masked failure.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

TOPIC_ANALYSIS_CHANGED: str = "analysis.changed"


class EventHub(Protocol):
    def publish(self, topic: str, payload: dict[str, Any]) -> None: ...


class _Slot:
    hub: EventHub | None = None


def set_hub(hub: EventHub | None) -> None:
    _Slot.hub = hub


def hub_registered() -> bool:
    """True when the engine registered a live hub in this process."""
    return _Slot.hub is not None


def publish(topic: str, payload: dict[str, Any]) -> None:
    if _Slot.hub is not None:
        _Slot.hub.publish(topic, payload)


@dataclass(frozen=True, slots=True)
class AnalysisChangedCompletion:
    stable_id: str
    lane: str


def parse_queue_run_committed(stdout: str) -> list[AnalysisChangedCompletion]:
    """Committed own-lane writes from a ``queue_cli run --json`` stdout payload."""
    try:
        body = json.loads(stdout)
    except ValueError:
        return []
    if not isinstance(body, dict):
        return []
    raw = body.get("committed")
    if not isinstance(raw, list):
        return []
    out: list[AnalysisChangedCompletion] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        stable_id = item.get("stable_id")
        lane = item.get("lane")
        if isinstance(stable_id, str) and isinstance(lane, str):
            out.append(AnalysisChangedCompletion(stable_id, lane))
    return out


def relay_analysis_changed(
    completions: Sequence[AnalysisChangedCompletion | Mapping[str, str]],
) -> None:
    """Publish ``analysis.changed`` for each committed queue item in this process."""
    for item in completions:
        if isinstance(item, AnalysisChangedCompletion):
            stable_id, lane = item.stable_id, item.lane
        else:
            stable_id, lane = item["stable_id"], item["lane"]
        publish(TOPIC_ANALYSIS_CHANGED, {"stable_id": stable_id, "lane": lane})


def relay_queue_run_committed(stdout: str) -> None:
    """Relay every commit named in a finished ``queue_cli run --json`` reply."""
    relay_analysis_changed(parse_queue_run_committed(stdout))
