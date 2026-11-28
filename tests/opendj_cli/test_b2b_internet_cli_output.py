"""B2BNET-12 parity: ``opendj b2b_internet`` prints the engine's named state, not Link status.

[if] a human runs ``opendj b2b_internet`` [then] it prints the named state and invite countdown, [else stop].

- [if] the internet routes fall through to the Link status printer (role/peers/bpm Nones) [then] fail
- [if] an open invite prints without its expiry (seconds left and the UTC time) [then] fail
- [if] relay_unreachable prints without the engine's reason [then] fail
"""

from __future__ import annotations

import pytest

from apps.opendj_cli import link_cli

pytestmark = pytest.mark.requirement("B2BNET-12")

INVITE = {
    "code": "12-K7Q-4MX",
    "open": True,
    "attempts_left": 5,
    "state": "open",
    "error": None,
    "expires_at": "2026-10-14T19:59:30+00:00",
    "expires_in_s": 43170,
}


def _status(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "relay_url": "http://10.78.1.1:8787",
        "relay_error": None,
        "device_id": "a" * 32,
        "paired": False,
        "role": None,
        "peer_label": None,
        "paired_at": None,
        "invite": None,
        "channel": None,
        "restore_error": None,
        "state": "idle",
        "state_reason": None,
    }
    return {**base, **over}


def test_status_prints_the_state_and_the_invite_countdown(capsys: pytest.CaptureFixture[str]) -> None:
    link_cli._print_payload("/api/v1/b2b/internet", _status(invite=INVITE, state="inviting"))
    out = capsys.readouterr().out
    assert "state: inviting" in out, out
    assert "12-K7Q-4MX" in out and "43170 s" in out and "2026-10-14T19:59:30+00:00" in out, out
    assert "bpm:" not in out and "None" not in out, f"fell through to the Link status printer: {out}"


def test_the_invite_answer_alone_prints_its_expiry(capsys: pytest.CaptureFixture[str]) -> None:
    link_cli._print_payload("/api/v1/b2b/internet/invite", INVITE)
    out = capsys.readouterr().out
    assert "12-K7Q-4MX" in out and "expires in 43170 s" in out, out


def test_connected_and_unreachable_print_partner_and_reason(capsys: pytest.CaptureFixture[str]) -> None:
    channel = {
        "connected": True,
        "peer_present": True,
        "relay_connected": True,
        "connected_since": "2026-10-14T07:41:00+00:00",
        "sessions_established": 1,
        "frames_rejected": 0,
        "last_error": None,
    }
    link_cli._print_payload(
        "/api/v1/b2b/internet/accept",
        _status(paired=True, role="joiner", peer_label="Laptop A", channel=channel, state="connected"),
    )
    out = capsys.readouterr().out
    assert "state: connected" in out and "Laptop A" in out and "2026-10-14T07:41:00+00:00" in out, out
    reason = "relay_unreachable: cannot reach the B2B relay: ConnectError"
    link_cli._print_payload(
        "/api/v1/b2b/internet",
        _status(
            paired=True,
            channel=channel | {"connected": False, "relay_connected": False, "last_error": reason},
            state="relay_unreachable",
            state_reason=reason,
        ),
    )
    out = capsys.readouterr().out
    assert "state: relay_unreachable" in out and reason in out, out
