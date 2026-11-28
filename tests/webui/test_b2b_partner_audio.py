"""B2BAUDIO-02/06: partner-audio signalling between two engines, its door allowlist, and the intent.

Real HTTP: "dj-one" and "dj-two" are two FastAPI apps on loopback ports; the door case puts the
real ``peer_listener`` handler (the same ``admit_peer_read`` the in-engine B2B door uses) between
them with a bearer token.

- [if] a signal of an unknown kind, a malformed id, an SDP with no audio, an oversize SDP or an
  extra key is accepted [then] fail
- [if] dj-one's offer does not reach dj-two's /inbox, or its mDNS host candidate is not rewritten
  to dj-one's address while an IP candidate passes untouched [then] fail
- [if] the door forwards the outbox without the token, serves any other partner-audio path, or
  accepts a write to it [then] fail
- [if] either flag (link.tempo_sync, b2b.partner_audio) is off and a route answers [then] fail
- [if] a gain outside 0..2 or an unknown intent key is stored [then] fail
- [if] the status is a silent null: no page ever published, or the last status is older than the
  age limit, and ``applied_note`` does not say which and how old [then] fail (B2BAUDIO-11)
- [if] a status older than the limit is served as ``applied`` (a stale "connected" read as now),
  or a fresh one is withheld [then] fail
- [if] the page's own status post does not win over an older ui-mirror, or the door serves or
  accepts ``/status`` [then] fail
- [if] the level, the clock offset, its jitter or ``waiting_on`` are dropped from the status, or an
  unknown ``waiting_on`` is passed through [then] fail (B2BAUDIO-09, -10)
- [if] the adaptive delay (wanted, arrival, state), the late / never-arrived split, the room level,
  the room alignment, the codec reason or the signalling health are dropped from the status, or a
  value of the wrong type is passed through [then] fail (B2BAUDIO-13..15, -17, -18)
- [if] reads of the partner's door open a new connection each time (one lost first packet on
  Wi-Fi then costs a second, and the 1.5 s read times out) [then] fail (B2BAUDIO-18)
- [if] signalling, the door allowlist, the intent or the applied status breaks any line above [then] fail, [else stop].
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_pairing import b2b_door, peer_listener
from apps.b2b_session import partner_audio
from apps.webui.server.routes import b2b_partner_audio, b2b_peer
from tests.webui.test_b2b_shout import _clean_env, _free_port, served  # noqa: F401  # fixtures

pytestmark = [
    pytest.mark.requirement("B2BAUDIO-02"),
    pytest.mark.requirement("B2BAUDIO-06"),
    pytest.mark.requirement("B2BAUDIO-09"),
    pytest.mark.requirement("B2BAUDIO-10"),
    pytest.mark.requirement("B2BAUDIO-11"),
    pytest.mark.requirement("B2BAUDIO-13"),
    pytest.mark.requirement("B2BAUDIO-14"),
    pytest.mark.requirement("B2BAUDIO-15"),
    pytest.mark.requirement("B2BAUDIO-17"),
    pytest.mark.requirement("B2BAUDIO-18"),
]

OUTBOX = b2b_partner_audio.OUTBOX_ROUTE
TOKEN = "partner-audio-token-0123456789"
MDNS = "1f2e3d4c-5b6a-4789-8abc-def012345678.local"
SDP = (
    "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\n"
    "a=sctp-port:5000\r\n"
    f"a=candidate:1 1 udp 2113937151 {MDNS} 50000 typ host generation 0\r\n"
    "a=candidate:2 1 udp 2113937151 192.168.1.20 50001 typ host generation 0\r\n"
)


class _Flags:
    def __init__(self, link: bool = True, partner: bool = True) -> None:
        self.values = {"link.tempo_sync": link, "b2b.partner_audio": partner}

    def enabled(self, flag_id: str) -> bool:
        return self.values[flag_id]


def _app(link: bool = True, partner: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(b2b_partner_audio.router, prefix="/api/v1")
    app.state.feature_flags = _Flags(link, partner)
    return app


def _offer(**over: Any) -> dict[str, Any]:
    return {"kind": "offer", "rid": "receiver-0001", "sid": "sender-00001", "sdp": SDP, **over}


# ---------------------------------------------------------------- validation (pure)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"kind": "shout", "rid": "receiver-0001"}, "bad_kind"),
        ({"kind": "hello", "rid": "short"}, "bad_id"),
        ({"kind": "hello", "rid": "has space in it"}, "bad_id"),
        (_offer(sdp="m=application only"), "bad_sdp"),
        (_offer(sdp="v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"), "bad_sdp"),
        (_offer(sdp="v=0\r\nm=video 9 RTP/AVP 96\r\n"), "bad_sdp"),
        (_offer(sdp="v=0\r\nm=application " + "x" * partner_audio.MAX_SDP_BYTES), "sdp_too_large"),
        ({"kind": "hello", "rid": "receiver-0001", "url": "http://elsewhere"}, "bad_message"),
        ({"kind": "ice", "rid": "receiver-0001", "sid": "sender-00001", "candidate": "rm -rf /"}, "bad_candidate"),
        ("not an object", "bad_message"),
    ],
)
def test_validate_signal_refuses_with_a_named_code(body: Any, code: str) -> None:
    with pytest.raises(partner_audio.SignalError) as refused:
        partner_audio.validate_signal(body)
    assert refused.value.code == code, f"if {body!r} is refused as {refused.value.code} not {code} then broken"


def test_validate_signal_keeps_a_well_formed_offer_and_hello() -> None:
    assert partner_audio.validate_signal(_offer()) == _offer()
    assert partner_audio.validate_signal({"kind": "hello", "rid": "receiver-0001"}) == {
        "kind": "hello",
        "rid": "receiver-0001",
    }
    assert (
        partner_audio.validate_signal({"kind": "ice", "rid": "receiver-0001", "sid": "sender-00001", "candidate": ""})[
            "candidate"
        ]
        == ""
    )


def test_outbox_since_returns_only_newer_and_a_stable_epoch() -> None:
    box = partner_audio.Outbox()
    for i in range(3):
        box.post({"kind": "hello", "rid": f"receiver-000{i}"})
    page = box.since(1)
    assert [m["seq"] for m in page["messages"]] == [2, 3], "if since=1 does not return seqs 2 and 3 then broken"
    assert page["seq"] == 3 and page["epoch"] == box.since(0)["epoch"]
    assert partner_audio.Outbox().epoch != box.epoch, "if two engine lives share an epoch then a reader never resets"


def test_outbox_keeps_only_the_newest() -> None:
    box = partner_audio.Outbox()
    for i in range(partner_audio.OUTBOX_LEN + 5):
        box.post({"kind": "hello", "rid": f"receiver-{i:04d}"})
    seqs = [m["seq"] for m in box.since(0)["messages"]]
    assert len(seqs) == partner_audio.OUTBOX_LEN and seqs[-1] == partner_audio.OUTBOX_LEN + 5


def test_rewrite_replaces_only_mdns_host_candidates() -> None:
    out = partner_audio.rewrite_sdp(SDP, "10.77.0.1")
    assert "10.77.0.1 50000 typ host" in out and MDNS not in out, "if the mDNS host is not rewritten then broken"
    assert "192.168.1.20 50001 typ host" in out, "if an IP candidate is rewritten then broken"
    assert out.count("\r\n") == SDP.count("\r\n"), "if line endings change then the SDP is corrupt"
    srflx = "candidate:3 1 udp 1677729535 203.0.113.9 40000 typ srflx raddr 0.0.0.0 rport 0"
    assert partner_audio.rewrite_candidate(srflx, "10.77.0.1") == srflx


def test_intent_refuses_a_gain_outside_0_to_2() -> None:
    intent = partner_audio.Intent()
    with pytest.raises(partner_audio.SignalError):
        intent.update(None, None, 2.5)
    intent.update(None, True, 0.5)
    assert (intent.send, intent.receive, intent.gain) == (True, True, 0.5)


def test_shape_applied_is_none_for_a_malformed_mirror() -> None:
    assert partner_audio.shape_applied(None) is None
    assert partner_audio.shape_applied({"send": {}, "receive": {}}) is None
    good = {
        "send": {"state": "idle", "connected": False},
        "receive": {"state": "connected", "connected": True, "latency_ms": 41.5},
    }
    shaped = partner_audio.shape_applied(good)
    assert (
        shaped is not None and shaped["receive"]["latency_ms"] == 41.5 and shaped["receive"]["applied_delay_ms"] is None
    )
    assert (
        shaped["receive"]["codec"] is None
        and shaped["send"]["relay"] is None
        and shaped["send"]["skipped_packets"] is None
    )
    full = partner_audio.shape_applied(
        {
            "send": {
                "state": "connected",
                "connected": True,
                "relay": "worker",
                "codec": "opus",
                "skipped_packets": 12,
                "uncopied_packets": 3,
            },
            "receive": {"state": "connected", "connected": True, "relay": "main", "codec": "pcm"},
        }
    )
    assert full is not None
    sent = full["send"]
    assert (sent["relay"], sent["codec"], sent["skipped_packets"], sent["uncopied_packets"]) == (
        "worker",
        "opus",
        12,
        3,
    )
    assert (full["receive"]["relay"], full["receive"]["codec"]) == ("main", "pcm")
    odd = partner_audio.shape_applied(
        {
            "send": {"state": "idle", "connected": False, "relay": "gpu", "codec": "mp3", "skipped_packets": "many"},
            "receive": {"state": "off", "connected": False},
        }
    )
    assert odd is not None and (odd["send"]["relay"], odd["send"]["codec"], odd["send"]["skipped_packets"]) == (
        None,
        None,
        None,
    )


# ---------------------------------------------------------------- door allowlist


def test_door_admits_the_outbox_only_with_the_token() -> None:
    expected = f"Bearer {TOKEN}".encode()
    admit = peer_listener.admit_peer_read
    assert admit(f"{OUTBOX}?since=3", "GET", f"Bearer {TOKEN}", expected, b"no") == f"{OUTBOX}?since=3"
    assert admit(OUTBOX, "GET", None, expected, b"no") == (401, b"no"), "if no token is admitted then broken"
    assert admit(OUTBOX, "GET", "Bearer wrong", expected, b"no") == (401, b"no")
    assert admit(OUTBOX, "GET", f"Bearer {TOKEN}", None, b"no") == (401, b"no"), "if unpaired admits then broken"
    assert admit(OUTBOX, "POST", f"Bearer {TOKEN}", expected, b"no") == (405, b"")
    assert admit(f"{OUTBOX}?since=-1", "GET", f"Bearer {TOKEN}", expected, b"no")[0] == 422
    for path in ("/api/v1/b2b/partner-audio", "/api/v1/b2b/partner-audio/signal", "/api/v1/b2b/partner-audio/inbox"):
        refused = admit(path, "GET", f"Bearer {TOKEN}", expected, b"no")
        assert isinstance(refused, tuple) and refused[0] == 404, f"if the door serves {path} then broken"


# ---------------------------------------------------------------- routes, two engines


@pytest.mark.parametrize(("link", "partner"), [(False, True), (True, False)])
@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", ""), ("PUT", ""), ("POST", "/signal"), ("POST", "/status"), ("GET", "/outbox"), ("GET", "/inbox")],
)
def test_every_route_is_403_with_either_flag_off(link: bool, partner: bool, method: str, path: str) -> None:
    response = TestClient(_app(link, partner)).request(method, f"/api/v1/b2b/partner-audio{path}", json={})
    assert response.status_code == 403, f"if {method} {path} answers {response.status_code} with a flag off then broken"


def test_intent_put_refuses_bad_gain_and_unknown_keys() -> None:
    client = TestClient(_app())
    assert client.put("/api/v1/b2b/partner-audio", json={"gain": 3.0}).status_code == 422
    assert client.put("/api/v1/b2b/partner-audio", json={"volume": 1.0}).status_code == 422
    assert client.put("/api/v1/b2b/partner-audio", json={"receive": "yes"}).status_code == 422
    body = client.put("/api/v1/b2b/partner-audio", json={"receive": True, "gain": 0.75}).json()
    assert body["intent"]["receive"] is True and body["intent"]["gain"] == 0.75 and body["intent"]["send"] is True


def test_signal_post_refuses_a_bad_message() -> None:
    client = TestClient(_app())
    refused = client.post("/api/v1/b2b/partner-audio/signal", json={"kind": "offer", "rid": "receiver-0001"})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "bad_id"


def test_offer_crosses_the_token_door_with_its_mdns_candidate_rewritten(served: Any) -> None:  # noqa: F811
    dj_one, dj_two = served(_app()), served(_app())
    listener = ThreadingHTTPServer(("127.0.0.1", 0), peer_listener.make_handler(dj_one, TOKEN))
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    door = f"http://127.0.0.1:{listener.server_address[1]}"
    try:
        posted = httpx.post(f"{dj_one}/api/v1/b2b/partner-audio/signal", json=_offer())
        assert posted.status_code == 200, posted.text
        assert httpx.put(f"{dj_two}/api/v1/b2b/peer", json={"url": door, "token": TOKEN}).status_code == 200
        inbox = httpx.get(f"{dj_two}/api/v1/b2b/partner-audio/inbox?since=0")
        assert inbox.status_code == 200, inbox.text
        body = inbox.json()
        assert [m["kind"] for m in body["messages"]] == ["offer"], "if the offer does not cross the door then broken"
        sdp = body["messages"][0]["sdp"]
        assert "127.0.0.1 50000 typ host" in sdp and MDNS not in sdp, (
            "if the mDNS candidate is not rewritten then broken"
        )
        assert httpx.get(f"{dj_two}/api/v1/b2b/partner-audio/inbox?since={body['seq']}").json()["messages"] == []
        assert (
            httpx.put(f"{dj_two}/api/v1/b2b/peer", json={"url": door, "token": "wrong-token-0123456789"}).status_code
            == 200
        )
        refused = httpx.get(f"{dj_two}/api/v1/b2b/partner-audio/inbox?since=0")
        assert refused.status_code == 502 and refused.json()["detail"]["code"] == "peer_refused"
        assert httpx.post(f"{door}{OUTBOX}", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 405
    finally:
        listener.shutdown()
        listener.server_close()


def test_inbox_without_a_peer_names_why(served: Any) -> None:  # noqa: F811
    refused = httpx.get(f"{served(_app())}/api/v1/b2b/partner-audio/inbox?since=0")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "no_peer_url"


# ---------------------------------------------------------------- B2BAUDIO-09..11: the applied status


def _page_status(*, hidden: bool = False, connected: bool = True, **receive: Any) -> dict[str, Any]:
    """What a page publishes (its ui-mirror ``partner_audio``, and the body of its status post)."""
    return {
        "page_hidden": hidden,
        "send": {"state": "idle", "connected": False, "reconnects": 0, "waiting_on": None},
        "receive": {
            "state": "connected" if connected else "requesting",
            "connected": connected,
            "reconnects": 0,
            "latency_ms": 55.0,
            "applied_delay_ms": 55.0,
            **receive,
        },
    }


def _published(
    age_s: float, now: float, *, source: str = "status", hidden: bool | None = False, latency: float = 55.0
) -> partner_audio.Published:
    shaped = partner_audio.shape_applied(_page_status(latency_ms=latency))
    assert shaped is not None
    return partner_audio.Published(shaped, now - age_s, source, hidden)  # type: ignore[arg-type]


def test_shape_applied_keeps_level_clock_offset_and_waiting_on() -> None:
    shaped = partner_audio.shape_applied(
        _page_status(
            level_peak_dbfs=-12.3,
            level_rms_dbfs=-20.1,
            clock_offset_ms=1234.56,
            clock_offset_jitter_ms=0.42,
            clock_offset_bound_ms=0.9,
            waiting_on="partner_audio_context_suspended",
            notice="partner's audio hasn't started (they need to click their page)",
        )
    )
    assert shaped is not None
    receive = shaped["receive"]
    assert (receive["level_peak_dbfs"], receive["level_rms_dbfs"]) == (-12.3, -20.1)
    assert (receive["clock_offset_ms"], receive["clock_offset_jitter_ms"], receive["clock_offset_bound_ms"]) == (
        1234.56,
        0.42,
        0.9,
    )
    assert receive["waiting_on"] == "partner_audio_context_suspended" and "click their page" in receive["notice"]
    absent = partner_audio.shape_applied(_page_status())
    assert (
        absent is not None
        and absent["receive"]["level_peak_dbfs"] is None
        and absent["receive"]["clock_offset_ms"] is None
    )
    assert absent["receive"]["waiting_on"] is None and absent["send"]["waiting_on"] is None
    odd = partner_audio.shape_applied(_page_status(waiting_on="reticulating splines", level_peak_dbfs="loud"))
    assert odd is not None and odd["receive"]["waiting_on"] is None and odd["receive"]["level_peak_dbfs"] is None, (
        "if an unknown waiting_on or a non-number level is passed through then broken"
    )
    suspended = partner_audio.shape_applied(
        {**_page_status(), "send": {"state": "connected", "connected": True, "waiting_on": "audio_context_suspended"}}
    )
    assert suspended is not None and suspended["send"]["waiting_on"] == "audio_context_suspended"


def test_applied_view_is_never_a_silent_null() -> None:
    limit = b2b_peer.MAX_MIRROR_AGE_S
    never = partner_audio.applied_view([], 100.0, limit)
    assert never["applied"] is None and never["stale_ms"] is None
    assert never["applied_note"] == partner_audio.NEVER_PUBLISHED_NOTE, "if no status and no reason then a silent null"

    fresh = partner_audio.applied_view([_published(1.0, 100.0)], 100.0, limit)
    assert fresh["applied"] is not None and fresh["stale_ms"] == 1000 and fresh["applied_note"] is None
    assert fresh["applied_source"] == "status" and fresh["last_applied"] is None

    at_limit = partner_audio.applied_view([_published(limit, 100.0)], 100.0, limit)
    assert at_limit["applied"] is not None, "if a status exactly at the age limit is withheld then the limit moved"

    hidden = partner_audio.applied_view([_published(73.0, 100.0, hidden=True)], 100.0, limit)
    assert hidden["applied"] is None, "if a 73 s old status is served as applied then a stale connected reads as now"
    assert hidden["applied_note"] == "page hidden, status 73 s old" and hidden["stale_ms"] == 73000
    assert hidden["page_hidden"] is True
    assert hidden["last_applied"]["receive"]["latency_ms"] == 55.0, (
        "if the stale status is dropped then nothing to diagnose with"
    )

    quiet = partner_audio.applied_view([_published(40.0, 100.0, hidden=False)], 100.0, limit)
    assert quiet["applied"] is None and quiet["applied_note"].startswith("no status from the page for 40 s")
    assert "hidden" not in quiet["applied_note"], (
        "if a visible page that went quiet is called hidden then the note lies"
    )


def test_applied_view_serves_the_freshest_road() -> None:
    limit = b2b_peer.MAX_MIRROR_AGE_S
    both = [
        _published(60.0, 100.0, source="mirror", latency=41.0),
        _published(0.5, 100.0, source="status", latency=58.0),
    ]
    view = partner_audio.applied_view(both, 100.0, limit)
    assert view["applied_source"] == "status" and view["applied"]["receive"]["latency_ms"] == 58.0
    view = partner_audio.applied_view(list(reversed(both)), 100.0, limit)
    assert view["applied_source"] == "status", "if the order of the roads picks the answer then broken"
    newer_mirror = [
        _published(0.2, 100.0, source="mirror", latency=41.0),
        _published(2.0, 100.0, source="status", latency=58.0),
    ]
    assert partner_audio.applied_view(newer_mirror, 100.0, limit)["applied_source"] == "mirror"


def test_status_post_is_served_with_its_age_and_refused_when_malformed() -> None:
    app = _app()
    client = TestClient(app)
    before = client.get("/api/v1/b2b/partner-audio").json()
    assert before["applied"] is None and before["applied_note"] == partner_audio.NEVER_PUBLISHED_NOTE
    assert client.post("/api/v1/b2b/partner-audio/status", json={"send": {}, "receive": {}}).status_code == 422
    oversize = {**_page_status(), "padding": "x" * 9000}
    assert client.post("/api/v1/b2b/partner-audio/status", json=oversize).status_code == 413
    assert client.post("/api/v1/b2b/partner-audio/status", content=b"not json").status_code == 422
    posted = client.post("/api/v1/b2b/partner-audio/status", json=_page_status(hidden=True, level_peak_dbfs=-9.5))
    assert posted.status_code == 200, posted.text
    status = client.get("/api/v1/b2b/partner-audio").json()
    assert status["applied"]["receive"]["connected"] is True and status["receiving"] is True
    assert status["applied_source"] == "status" and status["page_hidden"] is True and status["applied_note"] is None
    assert isinstance(status["stale_ms"], int) and 0 <= status["stale_ms"] < 3000
    assert status["level_peak_dbfs"] == -9.5 and status["waiting_on"] is None

    # The same status, 73 s on (the page's tab is hidden and it has not published since).
    stored = getattr(app.state, b2b_partner_audio._STATUS_KEY)
    setattr(
        app.state,
        b2b_partner_audio._STATUS_KEY,
        partner_audio.Published(stored.applied, stored.at - 73.0, stored.source, stored.page_hidden),
    )
    stale = client.get("/api/v1/b2b/partner-audio").json()
    assert stale["applied"] is None and stale["receiving"] is None
    assert stale["applied_note"] in ("page hidden, status 73 s old", "page hidden, status 74 s old"), stale[
        "applied_note"
    ]
    assert stale["last_applied"]["receive"]["connected"] is True


def test_the_ui_mirror_still_carries_the_status_when_the_page_posts_none() -> None:
    app = _app()
    client = TestClient(app)
    app.state.ui_mirror = {"partner_audio": _page_status(connected=False)}
    app.state.ui_mirror_received_monotonic = b2b_partner_audio.monotonic()
    status = client.get("/api/v1/b2b/partner-audio").json()
    assert status["applied_source"] == "mirror" and status["applied"]["receive"]["state"] == "requesting"
    assert status["receiving"] is False


def test_the_door_does_not_serve_the_status_route() -> None:
    def door_serves(path: str) -> bool:
        return any(pattern.fullmatch(path) for pattern, _methods, _params in peer_listener.ALLOWED)

    assert door_serves(OUTBOX), "control: the door does serve the outbox, so this probe can say yes"
    assert not door_serves("/api/v1/b2b/partner-audio/status"), (
        "if the partner can read or write this laptop's status through the door then broken"
    )


# ---------------------------------------------------------------- B2BAUDIO-13..15, -17, -18: the second real-Mac round


def test_shape_applied_keeps_the_adaptive_delay_the_loss_split_room_level_alignment_and_codec_reason() -> None:
    page = _page_status(
        jitter_target_ms=92.5,
        jitter_wanted_ms=95,
        arrival_delay_ms=71.2,
        target_state="raise",
        network_gap_ms=18.4,
        packets_late=12,
        packets_lost_network=3,
        packets_lost=15,
        room_level_peak_dbfs=-120,
        room_level_rms_dbfs=-120,
        room_alignment_ms=-1.5,
        codec="opus",
        codec_reason="congested: dropped 40 of 562 packets in 3 s",
    )
    page["send"] |= {
        "codec": "opus",
        "codec_reason": "congested: dropped 40 of 562 packets in 3 s",
        "codec_changes": 1,
        "codec_clean_s": 12,
        "codec_retry_after_s": 30,
        "feed_gap_ms": 10.7,
        "codec_canary": True,
        "buffered_peak_bytes": 2088,
    }
    page["signal"] = {
        "ok": False,
        "failures": 3,
        "failing_for_ms": 2400,
        "failures_total": 9,
        "last_error": "GET /inbox: HTTP 502 peer_unreachable ReadTimeout",
        "door_rtt_ms": None,
    }
    shaped = partner_audio.shape_applied(page)
    assert shaped is not None
    receive, send, signal = shaped["receive"], shaped["send"], shaped["signal"]
    assert (receive["jitter_target_ms"], receive["jitter_wanted_ms"], receive["arrival_delay_ms"]) == (92.5, 95, 71.2)
    assert (receive["target_state"], receive["network_gap_ms"]) == ("raise", 18.4)
    assert (receive["packets_late"], receive["packets_lost_network"], receive["packets_lost"]) == (12, 3, 15), (
        "if late and never-arrived are not carried apart then broken"
    )
    assert (receive["room_level_peak_dbfs"], receive["room_level_rms_dbfs"]) == (-120, -120), (
        "if a muted receiver's room level (-120, silence) is dropped then the mute cannot be proven"
    )
    assert receive["room_alignment_ms"] == -1.5
    assert receive["codec_reason"] == send["codec_reason"] == "congested: dropped 40 of 562 packets in 3 s"
    assert (send["codec_changes"], send["codec_clean_s"], send["codec_retry_after_s"], send["feed_gap_ms"]) == (
        1,
        12,
        30,
        10.7,
    )
    assert (send["codec_canary"], send["buffered_peak_bytes"]) == (True, 2088)
    assert signal == {
        "ok": False,
        "failures": 3,
        "failing_for_ms": 2400,
        "failures_total": 9,
        "last_error": "GET /inbox: HTTP 502 peer_unreachable ReadTimeout",
        "door_rtt_ms": None,
    }

    absent = partner_audio.shape_applied(_page_status())
    assert absent is not None
    assert absent["receive"]["room_level_peak_dbfs"] is None, "if a level nobody measured reads as a number then broken"
    assert absent["receive"]["room_alignment_ms"] is None and absent["receive"]["packets_late"] is None
    assert absent["receive"]["target_state"] is None and absent["receive"]["codec_reason"] is None
    assert absent["signal"] is None, "if an older page (no signal block) gets an invented one then broken"
    assert absent["send"]["codec_canary"] is None, (
        "if an older page is said to send (or not send) a test load then broken"
    )

    odd = _page_status(target_state="warp", room_level_peak_dbfs="quiet", packets_late=True, codec_reason=42)
    odd["signal"] = {"ok": "yes", "failures": "many", "last_error": 7}
    shaped_odd = partner_audio.shape_applied(odd)
    assert shaped_odd is not None
    assert shaped_odd["receive"]["target_state"] is None and shaped_odd["receive"]["room_level_peak_dbfs"] is None
    assert shaped_odd["receive"]["packets_late"] is None and shaped_odd["receive"]["codec_reason"] is None
    assert shaped_odd["signal"] == {
        "ok": None,
        "failures": None,
        "failing_for_ms": None,
        "failures_total": None,
        "last_error": None,
        "door_rtt_ms": None,
    }, "if a wrong-typed value is passed through then broken"
    long_reason = partner_audio.shape_applied(_page_status(codec_reason="x" * 5000))
    assert long_reason is not None and len(long_reason["receive"]["codec_reason"]) == partner_audio.MAX_REASON_CHARS


def test_the_status_summary_carries_the_room_level_alignment_and_the_poll_health() -> None:
    app = _app()
    client = TestClient(app)
    page = _page_status(room_level_peak_dbfs=-120, room_alignment_ms=0.4, packets_late=7, packets_lost_network=1)
    page["signal"] = {
        "ok": True,
        "failures": 0,
        "failing_for_ms": 0,
        "failures_total": 4,
        "last_error": None,
        "door_rtt_ms": 6.5,
    }
    assert client.post("/api/v1/b2b/partner-audio/status", json=page).status_code == 200
    status = client.get("/api/v1/b2b/partner-audio").json()
    assert status["room_level_peak_dbfs"] == -120 and status["room_alignment_ms"] == 0.4
    assert (status["packets_late"], status["packets_lost_network"]) == (7, 1)
    assert status["signal_ok"] is True
    empty = TestClient(_app()).get("/api/v1/b2b/partner-audio").json()
    assert empty["room_level_peak_dbfs"] is None and empty["room_alignment_ms"] is None and empty["signal_ok"] is None


class _CountingDoor:
    """A real HTTP/1.1 keep-alive server (as the in-engine paired door is) that counts the TCP
    connections it accepted."""

    def __init__(self) -> None:
        self.connections = 0
        self.requests = 0
        self.sockets: list[socket.socket] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                outer.connections += 1
                outer.sockets.append(self.request)
                super().setup()

            def do_GET(self) -> None:
                outer.requests += 1
                body = json.dumps({"epoch": "e", "seq": 0, "messages": []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def hang_up(self) -> None:
        """Close every accepted connection from this end, as a restarted engine or an idle limit does."""
        for conn in self.sockets:
            with contextlib.suppress(OSError):  # already closed by the client
                conn.shutdown(socket.SHUT_RDWR)
            conn.close()
        self.sockets.clear()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _request_for(url: str, token: str = TOKEN) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(b2b_peer_config={"url": url, "token": token})))


def test_reads_of_the_partners_door_reuse_one_connection() -> None:
    door, other = _CountingDoor(), _CountingDoor()
    try:
        for since in range(6):
            _url, response, _rtt = b2b_peer._peer_get(_request_for(door.url), f"{OUTBOX}?since={since}")
            assert response.status_code == 200
        assert door.requests == 6, "control: every read reached the door"
        assert door.connections == 1, (
            f"{door.connections} connections for 6 reads: each read pays a TCP handshake, and one lost first packet "
            "on Wi-Fi costs the 1 s initial retransmit timeout, most of the 1.5 s read budget"
        )
        # A new partner gets its own connection, and the old one is not used for it.
        b2b_peer._peer_get(_request_for(other.url), f"{OUTBOX}?since=0")
        assert (other.requests, other.connections, door.requests) == (1, 1, 6)
    finally:
        door.close()
        other.close()
        b2b_peer.close_peer_client()


def test_a_door_that_closed_the_kept_connection_is_read_again_not_reported_unreachable() -> None:
    door = _CountingDoor()
    try:
        b2b_peer._peer_get(_request_for(door.url), f"{OUTBOX}?since=0")
        assert door.connections == 1
        door.hang_up()  # the partner's engine restarted, or its idle limit passed
        time.sleep(0.2)
        _url, response, _rtt = b2b_peer._peer_get(_request_for(door.url), f"{OUTBOX}?since=1")
        assert response.status_code == 200, (
            "if a dead kept connection is reported as an unreachable partner then broken"
        )
        assert door.connections == 2, "control: the second read did need a new connection (the first really was closed)"
        with pytest.raises(Exception) as refused:
            b2b_peer._peer_get(_request_for("http://127.0.0.1:9"), f"{OUTBOX}?since=0")
        assert getattr(refused.value, "detail", {}).get("code") == "peer_unreachable", (
            "control: a door that is not there still fails"
        )
    finally:
        door.close()
        b2b_peer.close_peer_client()


class _PairedHost:
    """The least a paired door asks of its engine: a token, and nothing else running."""

    device_id = "device-under-test"
    label = "laptop"
    nearby = None
    relay = None

    def paired_token(self) -> str | None:
        return TOKEN

    def invite_open(self) -> bool:
        return False

    def pair_start(self, body: dict[str, Any], source_ip: str) -> dict[str, Any]:
        raise AssertionError("not pairing in this test")

    def pair_finish(self, body: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("not pairing in this test")


@pytest.mark.requirement("B2BAUDIO-23")
def test_the_real_door_keeps_a_paired_read_connection_and_its_own_to_the_engine() -> None:
    """B2BAUDIO-23: the inbox poll goes page -> engine -> the partner's REAL door -> the partner's
    engine. The door used to close every paired-read connection and open a new one to its engine
    for each (with a new HTTP client, and its TLS setup, every time), so the kept-alive client of
    B2BAUDIO-18 kept nothing: measured on two Macs, 37 timeouts in 11 minutes against a busy one."""
    engine = _CountingDoor()  # stands in for the partner's engine behind its door
    door = b2b_door.Door(_PairedHost(), lambda: engine.url, 0, bind="127.0.0.1")
    accepted: list[Any] = []
    process_request = door._server.process_request

    def counting(request: Any, client_address: Any) -> None:
        accepted.append(client_address)
        process_request(request, client_address)

    door._server.process_request = counting  # type: ignore[method-assign]
    try:
        for since in range(6):
            _url, response, _rtt = b2b_peer._peer_get(
                _request_for(f"http://127.0.0.1:{door.port}"), f"{OUTBOX}?since={since}"
            )
            assert response.status_code == 200
            assert response.json() == {"epoch": "e", "seq": 0, "messages": []}, (
                "control: the engine's answer came through whole"
            )
        assert engine.requests == 6, "control: every read reached the engine behind the door"
        assert len(accepted) == 1, (
            f"the door accepted {len(accepted)} connections for 6 paired reads: it hangs up after each, so every "
            "poll pays a TCP handshake to a door that may be slow to accept"
        )
        assert engine.connections == 1, (
            f"the door opened {engine.connections} connections to its engine for 6 reads: a new client per read"
        )
        # Control: a refusal still answers, on the same connection, and the next read still works.
        refused = httpx.get(
            f"http://127.0.0.1:{door.port}{OUTBOX}", headers={"Authorization": "Bearer wrong"}, timeout=3.0
        )
        assert refused.status_code == 401
        _url, response, _rtt = b2b_peer._peer_get(_request_for(f"http://127.0.0.1:{door.port}"), f"{OUTBOX}?since=9")
        assert response.status_code == 200 and len(accepted) == 2, (
            "control: the refused read above was its own connection"
        )
    finally:
        door.stop()
        engine.close()
        b2b_peer.close_peer_client()
        peer_listener.close_engine_client()


@pytest.mark.requirement("B2BAUDIO-23")
def test_a_relayed_answer_without_a_length_closes_the_connection_after_it() -> None:
    """The other direction: an answer the engine does not delimit must not leave the partner
    waiting on a kept connection for a body that has no end."""

    class Undelimited(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"epoch": "e", "seq": 0, "messages": []}')

        def log_message(self, format: str, *args: object) -> None:
            return

    engine = ThreadingHTTPServer(("127.0.0.1", 0), Undelimited)
    threading.Thread(target=engine.serve_forever, daemon=True).start()
    door = b2b_door.Door(_PairedHost(), lambda: f"http://127.0.0.1:{engine.server_address[1]}", 0, bind="127.0.0.1")
    try:
        with httpx.Client(timeout=3.0) as client:
            response = client.get(f"http://127.0.0.1:{door.port}{OUTBOX}", headers={"Authorization": f"Bearer {TOKEN}"})
        assert response.status_code == 200
        assert response.json()["seq"] == 0, "if an undelimited answer hangs or is cut then broken"
        assert response.headers.get("connection", "").lower() == "close", (
            "if the door keeps a connection whose body had no length then broken"
        )
    finally:
        door.stop()
        engine.shutdown()
        engine.server_close()
        peer_listener.close_engine_client()


@pytest.mark.requirement("B2BAUDIO-22")
def test_a_connected_stream_that_plays_nothing_is_not_reported_as_playing() -> None:
    """B2BAUDIO-22, measured on two Macs: connected, error null, latency 40 ms, and 98.5% of the
    audio thrown away. ``receiving`` (connected) is not ``playing``."""
    app = _app()
    client = TestClient(app)

    def summary(**receive: Any) -> dict[str, Any]:
        assert client.post("/api/v1/b2b/partner-audio/status", json=_page_status(**receive)).status_code == 200
        return client.get("/api/v1/b2b/partner-audio").json()

    silent = summary(
        played_pct=1.5,
        packets_late=0,
        packets_discarded=54736,
        packets_lost_network=12,
        output_latency_ms=40,
        partner_output_latency_ms=2008,
    )
    assert silent["receiving"] is True, "control: the stream is connected"
    assert silent["playing"] is False, (
        "if a stream that conceals 98.5% of its output is reported as playing then broken"
    )
    assert (silent["played_pct"], silent["packets_discarded"], silent["packets_lost_network"]) == (1.5, 54736, 12)
    applied = silent["applied"]["receive"]
    assert (applied["output_latency_ms"], applied["partner_output_latency_ms"]) == (40, 2008)
    assert summary(played_pct=99.4)["playing"] is True, "if a playing stream is reported as not playing then broken"
    assert summary(played_pct=partner_audio.PLAYED_PCT_MIN)["playing"] is True
    unmeasured = summary()
    assert unmeasured["playing"] is None and unmeasured["played_pct"] is None, (
        "if nothing measured reads as playing (or not) then broken"
    )
    odd = summary(played_pct="most", packets_discarded=True, output_latency_ms="fast")
    assert (
        odd["playing"] is None
        and odd["packets_discarded"] is None
        and odd["applied"]["receive"]["output_latency_ms"] is None
    )


@pytest.mark.requirement("B2BAUDIO-23")
def test_a_read_that_meets_a_just_closed_connection_is_sent_once_more(monkeypatch: pytest.MonkeyPatch) -> None:
    """The door's idle limit, or its restart, can close the kept connection as a read goes out on
    it. That is one retry, not an unreachable partner; a door that keeps hanging up still is."""
    calls: list[str] = []

    def transport(hang_ups: int) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if len(calls) <= hang_ups:
                raise httpx.RemoteProtocolError("Server disconnected without sending a response.", request=request)
            return httpx.Response(200, json={"epoch": "e", "seq": 0, "messages": []})

        return httpx.MockTransport(handle)

    once = httpx.Client(transport=transport(1))
    monkeypatch.setattr(b2b_peer, "_kept_client", lambda: once)
    _url, response, _rtt = b2b_peer._peer_get(_request_for("http://partner.invalid:1"), f"{OUTBOX}?since=0")
    assert response.status_code == 200, (
        "if one hang-up on a kept connection is reported as an unreachable partner then broken"
    )
    assert len(calls) == 2

    calls.clear()
    always = httpx.Client(transport=transport(99))
    monkeypatch.setattr(b2b_peer, "_kept_client", lambda: always)
    with pytest.raises(Exception) as refused:
        b2b_peer._peer_get(_request_for("http://partner.invalid:1"), f"{OUTBOX}?since=0")
    assert getattr(refused.value, "detail", {}).get("code") == "peer_unreachable"
    assert len(calls) == 2, f"if a door that keeps hanging up is retried without end then broken ({len(calls)} tries)"
