"""LINK-118: a Link session move reaches the page as one ``link.changed`` invalidation.

The FOLLOWING page used to learn a new session tempo only on its next 4 Hz ``/link/clock`` poll,
so every tempo or timeline move waited 0 to 250 ms for a poll whose phase never changes during a
session (the B2B soak's clean profile sat at that floor). Now the engine's Carabiner client calls
its owner on a real move and the route publishes ``link.changed`` on the WebSocket invalidation
bus; the page re-reads the clock at once (ADR-0177-link-session-push).

A real loopback server speaks Carabiner's line protocol, so the client's socket, reader thread
and parser run for real; the hub is a recorder registered through the engine's one publish seam.

- [if] a tempo change on Carabiner after a JOIN publishes nothing [then] broken
- [if] liveness answers with the same session publish [then] broken (an invalidation per second)
- [if] any route builds a CarabinerClient without the publishing hook [then] broken, [else stop]
  (that path, e.g. the B2B demo's virtual Link, would fall back to the 4 Hz floor)
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from apps.shared import events
from apps.webui.server.routes import link_tempo as link_routes
from tests.webui.test_link_tempo import FakeCarabiner, _app, _wait_for

pytestmark = [pytest.mark.requirement("LINK-118")]

ROUTES = Path(link_routes.__file__).parent


class _Recorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self.events.append((topic, payload))

    def topics(self) -> list[str]:
        with self._lock:
            return [topic for topic, _ in self.events]


@pytest.fixture
def hub() -> Iterator[_Recorder]:
    recorder = _Recorder()
    events.set_hub(recorder)
    yield recorder
    events.set_hub(None)


@pytest.fixture
def carabiner(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeCarabiner]:
    fake = FakeCarabiner()
    monkeypatch.setenv("MDT_CARABINER_PORT", str(fake.port))
    yield fake
    fake.close()


def test_a_tempo_move_after_join_publishes_one_link_changed(hub: _Recorder, carabiner: FakeCarabiner) -> None:
    http = _app(True)
    assert http.post("/api/v1/link", json={"enabled": True}).status_code == 200
    _wait_for(lambda: http.get("/api/v1/link").json()["connected"])
    _wait_for(lambda: hub.topics().count(link_routes.LINK_CHANGED_TOPIC) == 1)  # the first session state
    for _ in range(3):  # liveness answers: same tempo, same timeline
        carabiner.push_status()
    carabiner.bpm = 130.56  # a peer moved the session tempo
    carabiner.push_status()
    _wait_for(lambda: hub.topics().count(link_routes.LINK_CHANGED_TOPIC) >= 2)
    carabiner.push_status()
    http.get("/api/v1/link")  # a round trip, so every line above has been read
    assert hub.topics().count(link_routes.LINK_CHANGED_TOPIC) == 2, (
        f"if a liveness answer publishes, or the tempo move does not, then broken: {hub.events}"
    )
    http.post("/api/v1/link", json={"enabled": False})


def test_every_route_that_dials_carabiner_uses_the_publishing_client() -> None:
    builders = {
        path.name: len(re.findall(r"\bCarabinerClient\(", path.read_text())) for path in sorted(ROUTES.glob("*.py"))
    }
    assert builders.get("link_tempo.py") == 1, f"the one builder lives in link_tempo.new_link_client: {builders}"
    rogue = {name: count for name, count in builders.items() if count and name != "link_tempo.py"}
    assert not rogue, f"if a route builds CarabinerClient itself (no link.changed hook) then broken: {rogue}"
    demo = (ROUTES / "b2b_demo.py").read_text()
    assert "new_link_client(" in demo, "if the B2B demo's virtual Link join skips the publishing client then broken"
