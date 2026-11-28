"""The ahead-analysis drain never queues USB stick track ids (#15538, parent #11462).

A stick track already carries rekordbox beat analysis, so a next-up list or a
deck bump naming a ``usb-`` id must not queue own analysis for it.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.webui.server import ahead_analysis as aa
from apps.webui.server.routes import ahead_analysis as ahead_routes
from tests.health_lights.test_ahead_analysis import World


def _drain() -> aa.AheadDrain:
    return World([]).drain()


def test_set_next_up_drops_stick_ids() -> None:
    """[if] next-up names stick and library ids [then] only the library ids are kept, in order, [else stop]."""
    drain = _drain()
    assert drain.set_next_up(["usb-ABCD-12", "lib-1", "usb-ABCD-13", "lib-2"]) == ["lib-1", "lib-2"]


def test_bump_of_a_stick_id_queues_nothing() -> None:
    """[if] a stick id is bumped [then] nothing is queued and the pending set is unchanged, [else stop]."""
    drain = _drain()
    drain.bump("lib-1")
    before = drain._ranking()
    drain.bump("usb-ABCD-12")
    assert drain._ranking() == before == ["lib-1"]


def test_next_up_route_with_only_stick_ids_answers_an_empty_list() -> None:
    """[if] PUT next-up names only stick ids [then] it answers 200 with an empty next_up, [else stop]."""
    app = FastAPI()
    app.include_router(ahead_routes.router, prefix="/api/v1")
    app.state.ahead_analysis = _drain()
    response = TestClient(app).put(
        "/api/v1/ahead-analysis/next-up", json={"stable_ids": ["usb-ABCD-12", "usb-ABCD-13"]}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "next_up": []}
