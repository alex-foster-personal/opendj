"""B2BBOOTH-110: the booth transfer's media path is the LAN door only, and says so by name.

Audio bytes go laptop to laptop; the internet relay carries door messages, not media
(ADR-0155-b2b-paired-channel). So the transfer asks ``b2b_peer.lan_host_for_media`` for the
partner it fetches from, exactly as partner audio does, instead of reading a host out of a URL:
over an internet-only pairing the deck's resolution reads ``failed: needs_lan_path`` (the 409
code), never a 500 ``bad_peer_url`` and never the misleading ``no_peer_url``.

The channels here are the product's own (``LanChannel``, ``InternetChannel``); the internet one
is handed a door that records what it was asked, so "the relay was never asked for media" is a
presence check on an empty record whose door demonstrably records (the first test's control).

- [if] the pairing is internet only [then] the media peer refuses ``needs_lan_path`` and the relay is never asked, [else stop].
- [if] the pairing is a LAN door [then] the media peer is that door with the pairing's bearer token (the overshoot control), [else stop].
- [if] there is no pairing [then] ``no_peer_url``, [else stop].
- [if] a partner loads a track over an internet-only pairing [then] the deck reads ``failed: needs_lan_path`` with the reason, [else stop].
- [if] the booth's datagram lane is aimed [then] its host comes from the same function, a hostless URL is a named 500, [else stop].
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException

from apps.b2b_session import booth_transfer as bt
from apps.b2b_session.peer_usb import PeerUsbError
from apps.b2b_transport.channel import INTERNET_LABEL, InternetChannel, LanChannel
from apps.b2b_transport.door import DoorAnswer, DoorRequest
from apps.webui.server.routes import b2b_booth, b2b_peer
from apps.webui.server.routes import b2b_booth_transfer_hook as hook

pytestmark = [pytest.mark.requirement("B2BBOOTH-110")]

TOKEN = "t0ken"
EPOCH = "c" * 16


class _RecordingDoor:
    """``InternetService.request``'s shape: records each door message and answers 200."""

    def __init__(self) -> None:
        self.sent: list[DoorRequest] = []

    def __call__(self, request: DoorRequest, timeout: float) -> DoorAnswer:
        self.sent.append(request)
        return DoorAnswer(200, "application/json", b"{}")


def test_the_recording_door_records_what_it_is_asked() -> None:
    """Control for the 'never asked' assertions below: this door does record a message."""
    door = _RecordingDoor()
    InternetChannel(door, TOKEN).get("/api/v1/b2b/usb/export?summary=1", 1.0)
    assert [r.path for r in door.sent] == ["/api/v1/b2b/usb/export"]


def test_an_internet_only_pairing_refuses_media_by_name_and_never_asks_the_relay() -> None:
    door = _RecordingDoor()
    with pytest.raises(PeerUsbError) as caught:
        hook.media_peer(InternetChannel(door, TOKEN))
    assert caught.value.code == "needs_lan_path"
    assert "LAN" in caught.value.message
    assert door.sent == []


def test_a_lan_pairing_is_the_media_peer_with_its_token() -> None:
    with httpx.Client() as client:
        assert hook.media_peer(LanChannel("http://192.0.2.7:8717", TOKEN, client)) == (
            "http://192.0.2.7:8717",
            {"Authorization": f"Bearer {TOKEN}"},
        )
        assert hook.media_peer(LanChannel("http://192.0.2.7:8717", None, client)) == ("http://192.0.2.7:8717", {})


def test_no_pairing_is_no_peer_url() -> None:
    with pytest.raises(PeerUsbError) as caught:
        hook.media_peer(None)
    assert caught.value.code == "no_peer_url"


def test_the_app_peer_reads_the_paired_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    """The hook's ``_peer(app)`` goes through ``b2b_peer.peer_channel``: with nothing paired it is
    ``no_peer_url``; with a LAN peer set on the app it is that door."""
    monkeypatch.delenv(b2b_peer.PEER_URL_ENV, raising=False)
    app = FastAPI()
    with pytest.raises(PeerUsbError) as caught:
        hook._peer(app)
    assert caught.value.code == "no_peer_url"
    setattr(app.state, b2b_peer._PEER_KEY, {"url": "http://192.0.2.9:8717", "token": TOKEN, "source": "runtime"})
    assert hook._peer(app) == ("http://192.0.2.9:8717", {"Authorization": f"Bearer {TOKEN}"})


def _load(body: bytes) -> dict[str, Any]:
    track = {
        "sha256": hashlib.sha256(body).hexdigest(),
        "bytes": len(body),
        "title": "T",
        "artist": "A",
        "bpm": 124.0,
        "key": "8A",
        "duration_s": 200.0,
        "owner_track_id": "owner-track-1",
    }
    return {"seq": 1, "by": "inviter", "pid": None, "op": {"op": "load", "deck": 3, "track": track}}


def test_a_partner_load_over_an_internet_pairing_reads_needs_lan_path(tmp_path: Path) -> None:
    door = _RecordingDoor()
    channel = InternetChannel(door, TOKEN)
    transfers = bt.BoothTransfers(
        tmp_path,
        peer=lambda: hook.media_peer(channel),
        find_owned=lambda _sha, _size: None,
        peer_lender_id=lambda: hook.media_peer(channel)[0],
        probe=False,
    )
    try:
        transfers.observe(EPOCH, "joiner", [_load(b"x" * 4096)])
        deadline = time.monotonic() + 10.0
        resolution = transfers.deck_resolution(3)
        while (resolution is None or resolution["state"] != "failed") and time.monotonic() < deadline:
            time.sleep(0.02)
            resolution = transfers.deck_resolution(3)
        assert resolution == {"state": "failed", "stable_id": None, "reason": "failed: needs_lan_path"}
        (row,) = transfers.status()["tracks"]
        assert "LAN" in row["error"]
        assert door.sent == []
    finally:
        transfers.close("test over")


# ---------------------------------------------------------------- the booth's datagram lane host


def test_the_datagram_lane_host_comes_from_lan_host_for_media() -> None:
    """The booth's other laptop-to-laptop path (the sealed UDP lane) takes its host from the same
    function: a LAN door gives a socket aimed at its host, the relay label refuses ``needs_lan_path``
    and a hostless URL is the named 500 ``bad_peer_url`` (it used to fall back to no lane in silence)."""
    lane = b2b_booth._datagram_channel("http://127.0.0.1:9", TOKEN, "inviter")
    assert lane is not None
    lane.close()
    for url, status, code in ((INTERNET_LABEL, 409, "needs_lan_path"), ("http://", 500, "bad_peer_url")):
        with pytest.raises(HTTPException) as caught:
            b2b_booth._datagram_channel(url, TOKEN, "inviter")
        assert (caught.value.status_code, caught.value.detail["code"]) == (status, code)
