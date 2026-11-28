"""OJ starts a saved Set and verifies presented master ownership over real HTTP routes.

[if] a Set starts [then] its presented first track becomes Auto DJ's master, [else stop].
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import threading
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import httpx
import pytest

from apps.engine_core.assistant import approval_modes as am
from apps.engine_core.assistant.agent_contract import ToolContext, ToolFailure
from apps.engine_core.assistant.oj_tools import sets
from apps.webui.server.routes import state as state_routes
from tests.engine_core.oj_tool_rig import SEED_TRACKS, OjRig, oj_rig

pytestmark = pytest.mark.requirement("OJ-16279")


@dataclasses.dataclass
class Page:
    """Synthesized page dependency; exercises the real tool, bus and mirror HTTP routes."""

    base: str
    presented: bool = True
    after_start: dict[str, Any] = dataclasses.field(default_factory=dict)
    after_master: dict[str, Any] = dataclasses.field(default_factory=dict)
    failed_order: str | None = None
    confirm_master: bool = True
    close_after_start: bool = False
    orders: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    started: threading.Event = dataclasses.field(default_factory=threading.Event)
    master: threading.Event = dataclasses.field(default_factory=threading.Event)
    _stop: threading.Event = dataclasses.field(default_factory=threading.Event)
    _failures: list[Exception] = dataclasses.field(default_factory=list)
    _deck: int = 2
    _track: str = "oj-003"

    def publish(
        self, *, master: bool = False, missing: tuple[str, ...] = (), master_deck: int | None = None, **overrides: Any
    ) -> None:
        target = {
            "stable_id": self._track,
            "playing": True,
            "audible": self.presented,
            "transport_pending": not self.presented,
            "is_master": master,
        }
        target.update(overrides)
        for key in missing:
            target.pop(key)
        httpx.put(
            f"{self.base}/api/v1/state/ui-mirror",
            json={
                "client_open": True,
                "master_deck": master_deck if master_deck is not None else (self._deck if master else 1),
                "decks": {
                    "1": {"stable_id": "oj-002", "playing": True, "audible": True, "is_master": not master},
                    str(self._deck): target,
                },
            },
            timeout=5,
        ).raise_for_status()

    def _claim_loop(self) -> None:
        try:
            with httpx.Client(base_url=self.base, timeout=5) as client:
                while not self._stop.is_set():
                    response = client.get("/api/v1/commands/next", params={"wait_ms": 100})
                    response.raise_for_status()
                    order = response.json()
                    if order is None:
                        continue
                    self.orders.append(order)
                    is_start = order["kind"] == "sequence"
                    if is_start:
                        self._deck = order["payload"][1]["deck"]
                        self._track = order["payload"][1]["stable_id"]
                        self.publish(**self.after_start)
                        if self.close_after_start:
                            client.delete("/api/v1/state/ui-mirror").raise_for_status()
                            self._stop.set()
                    else:
                        self.master.set()
                        if self.confirm_master:
                            self.publish(master=True, **self.after_master)
                    failed = self.failed_order == ("start" if is_start else "master")
                    steps = [{"status": "succeeded"} for _ in range(3 if is_start else 1)]
                    if failed:
                        steps[-1] = {"status": "failed", "error": "page refused this order"}
                    client.post(
                        f"/api/v1/commands/{order['id']}/result",
                        json={"steps": steps, "mirror_delta": {"changed": {}}},
                    ).raise_for_status()
                    if is_start:
                        self.started.set()
        except Exception as exc:
            logging.getLogger(__name__).exception("page dependency failed")
            self._failures.append(exc)

    @contextmanager
    def open(self) -> Iterator[Page]:
        httpx.put(
            f"{self.base}/api/v1/state/ui-mirror", json={"client_open": True, "decks": {}}, timeout=5
        ).raise_for_status()
        thread = threading.Thread(target=self._claim_loop, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self._stop.set()
            thread.join(timeout=6)
            assert not thread.is_alive(), "page dependency did not stop"
            assert not self._failures, self._failures
            httpx.delete(f"{self.base}/api/v1/state/ui-mirror", timeout=5).raise_for_status()


@pytest.fixture(autouse=True)
def verification_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sets, "SET_PLAY_VERIFY_TIMEOUT_S", 1.5)
    monkeypatch.setattr(sets, "SET_PLAY_POLL_INTERVAL_S", 0.02)


@pytest.fixture(scope="module")
def rig(tmp_path_factory: pytest.TempPathFactory) -> Iterator[OjRig]:
    with oj_rig(tmp_path_factory.mktemp("oj-set-play")) as running:
        yield running


def _set(rig: OjRig, order: list[str]) -> tuple[str, int]:
    created = httpx.post(f"{rig.base_url}/api/v1/playlists", json={"name": f"P {uuid.uuid4().hex[:6]}"}, timeout=15)
    created.raise_for_status()
    playlist_id = created.json()["playlist_id"]
    httpx.post(
        f"{rig.base_url}/api/v1/playlists/{playlist_id}/items:add",
        json={"stable_ids": [t.stable_id for t in SEED_TRACKS]},
        timeout=15,
    ).raise_for_status()
    saved = rig.run_tool("set_create", {"playlist_id": playlist_id, "name": "Opening", "stable_ids": order})
    return playlist_id, saved["set"]["set_id"]


def test_play_a_set_starts_then_hands_master_to_presented_deck(rig: OjRig) -> None:
    """[if] a Set starts [then] feed, load, play precede presented master handover, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003", "oj-001"])
    with Page(rig.base_url, presented=False).open() as page, ThreadPoolExecutor(max_workers=1) as pool:
        hearing_deck_1 = dataclasses.replace(rig, audible=True, audible_decks=frozenset({1}))
        pending = pool.submit(
            hearing_deck_1.run_tool, "set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2}
        )
        assert page.started.wait(timeout=5)
        assert not page.master.wait(timeout=0.25), "scheduled playback must not authorize master"
        assert not pending.done()
        page.presented = True
        page.publish()
        result = pending.result(timeout=5)
        mirror = httpx.get(f"{rig.base_url}/api/v1/state/ui-mirror", timeout=5).json()
        assert mirror["decks"]["1"]["playing"] is True
        assert mirror["master_deck"] == 2 and mirror["decks"]["2"]["is_master"] is True
    assert [o["payload"] for o in page.orders] == [
        [
            {"type": "autoplay_set", "playlist_id": playlist_id, "set_id": set_id},
            {"type": "load", "deck": 2, "stable_id": "oj-003"},
            {"type": "play", "playing": True, "deck": 2},
        ],
        {"type": "master", "deck": 2},
    ]
    assert [order["kind"] for order in page.orders] == ["sequence", "single"]
    assert result == {"set_id": set_id, "deck": 2, "first": "oj-003", "tracks": 2}


@pytest.mark.parametrize("audible_decks, expected_deck", [(frozenset(), 1), (frozenset({1}), 2)])
def test_automatic_deck_selection(rig: OjRig, audible_decks: frozenset[int], expected_deck: int) -> None:
    """[if] no deck is specified [then] the first silent deck becomes master, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-001"])
    context = dataclasses.replace(rig, audible=bool(audible_decks), audible_decks=audible_decks)
    with Page(rig.base_url).open() as page:
        result = context.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id})
    assert result["deck"] == expected_deck
    assert page.orders[-1]["payload"] == {"type": "master", "deck": expected_deck}


@pytest.mark.parametrize(
    "state",
    [
        {"audible": False, "transport_pending": True},
        {"audible": None},
        {"transport_pending": None},
        {"missing": ("audible",)},
        {"missing": ("transport_pending",)},
        {"playing": False},
        {"stable_id": "oj-002"},
    ],
)
def test_unpresented_or_incomplete_track_never_promoted(rig: OjRig, state: dict[str, Any]) -> None:
    """[if] presentation is unconfirmed [then] fail within the bound without master, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, after_start=state).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "command_failed"
    assert "deck 2" in caught.value.message and "presentation" in caught.value.message
    assert len(page.orders) == 1


def test_stale_mirror_never_authorizes_master(rig: OjRig, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the mirror is stale [then] even audible playback cannot authorize master, [else stop]."""
    # Age only the page dependency's arrival stamp; the tool still reads real HTTP.
    monkeypatch.setattr(state_routes, "_received_monotonic_s", lambda: 0.0)
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "command_failed"
    assert len(page.orders) == 1


@pytest.mark.parametrize("failed_order, count", [("start", 1), ("master", 2)])
def test_failed_steps_are_surfaced(rig: OjRig, failed_order: str, count: int) -> None:
    """[if] a page command fails [then] the failure is surfaced with no further orders, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, failed_order=failed_order).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "command_failed" and "page refused" in caught.value.message
    assert len(page.orders) == count


@pytest.mark.parametrize(
    "after_master", [{"stable_id": "oj-002"}, {"audible": False}, {"is_master": False}, {"master_deck": 1}]
)
def test_master_reply_requires_presented_track_readback(rig: OjRig, after_master: dict[str, Any]) -> None:
    """[if] master replies success without matching presented state [then] fail, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, after_master=after_master).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "command_failed"
    assert "master" in caught.value.message
    assert len(page.orders) == 2


def test_successful_command_without_master_confirmation_fails(rig: OjRig) -> None:
    """[if] master never changes in the mirror [then] command success is insufficient, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, confirm_master=False).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "command_failed" and "master" in caught.value.message
    assert len(page.orders) == 2


def test_page_closing_during_start_fails(rig: OjRig) -> None:
    """[if] the page closes after start [then] its disappearance fails the handover, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, close_after_start=True).open() as page, pytest.raises(ToolFailure) as caught:
        rig.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
    assert caught.value.code == "no_performance_page"
    assert len(page.orders) == 1


def test_track_replacement_before_presentation_aborts(rig: OjRig) -> None:
    """[if] the observed Set track is replaced before presentation [then] abort promotion, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-003"])
    with Page(rig.base_url, presented=False).open() as page, ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(rig.run_tool, "set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 2})
        assert page.started.wait(timeout=5)
        assert not page.master.wait(timeout=0.3)
        page.presented = True
        page.publish(stable_id="oj-002")
        with pytest.raises(ToolFailure) as caught:
            pending.result(timeout=5)
    assert caught.value.code == "command_failed" and "track changed" in caught.value.message
    assert len(page.orders) == 1


@pytest.mark.parametrize("mirror", [[], {"decks": []}, {"decks": {"2": []}}])
def test_malformed_mirror_fails_explicitly(mirror: Any) -> None:
    """[if] a mirror structure is malformed [then] fail explicitly with the deck number, [else stop]."""
    with pytest.raises(ToolFailure) as caught:
        sets._set_play_deck(mirror, 2)
    assert caught.value.code == "command_failed" and "deck 2" in caught.value.message


def test_verification_deadline_also_bounds_a_stalled_http_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] a mirror read stalls [then] the verification deadline cancels that read, [else stop]."""
    release = threading.Event()
    requested = threading.Event()

    class StalledMirror(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requested.set()
            assert release.wait(timeout=5), "verification did not cancel the stalled read"
            self.send_response(200)
            self.end_headers()

    monkeypatch.setattr(sets, "SET_PLAY_VERIFY_TIMEOUT_S", 0.3)
    with HTTPServer(("127.0.0.1", 0), StalledMirror) as server, ThreadPoolExecutor(max_workers=1) as pool:
        server.timeout = 2
        worker = pool.submit(server.handle_request)
        try:
            ctx = ToolContext(base_url=f"http://127.0.0.1:{server.server_port}", audible=False)
            with pytest.raises(ToolFailure) as caught:
                asyncio.run(sets._wait_set_play_deck(ctx, 2, "oj-003", require_master=False))
            assert requested.is_set(), "the deadline must cover an actual HTTP read"
            assert caught.value.code == "command_failed" and "presentation" in caught.value.message
        finally:
            release.set()
            worker.result(timeout=6)


def test_a_playing_deck_is_never_the_one_loaded(rig: OjRig) -> None:
    """[if] play-a-Set loads over the deck the room hears [then] the set cuts the music, [else stop]."""
    playlist_id, set_id = _set(rig, ["oj-001"])
    hearing_deck_1 = dataclasses.replace(rig, audible=True, audible_decks=frozenset({1}))
    with pytest.raises(ToolFailure) as caught:
        hearing_deck_1.run_tool("set_play", {"playlist_id": playlist_id, "set_id": set_id, "deck": 1})
    assert caught.value.code == "invalid_arguments" and "deck 1" in caught.value.message


def test_set_play_is_a_transitions_action() -> None:
    """[if] set_play is unplaced [then] it asks forever or runs unasked by accident, [else stop]."""
    assert am.group_of_tool("set_play") == "transitions"
