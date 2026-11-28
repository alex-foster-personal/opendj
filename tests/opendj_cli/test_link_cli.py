"""``opendj link_clock`` and the ``link_role`` route/verb (LINK-12, LINK-14 parity).

[if] POST /link/role on_air is sent via ``opendj api`` [then] link_clock reports on_air, [else stop].
[if] ``opendj link_role`` gets a value outside on_air|following [then] the verb parser refuses it, [else stop].
[if] ``opendj link_role on_air`` parses [then] it is the bus command the page's setLinkRole runs, [else stop].
[if] the link.tempo_sync flag is off [then] link_clock exits non-zero with the 403 reason, [else stop].
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from apps.opendj_cli import EXIT_FAILED, link_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.verbs import InvocationError, parse_invocation
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("LINK-12"), pytest.mark.requirement("LINK-14")]


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def _isolate_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")


def test_link_role_is_one_bus_verb_and_refuses_a_bad_value() -> None:
    assert parse_invocation(["link_role", "on_air"]).command == {"type": "link_role", "role": "on_air"}
    assert parse_invocation(["link_role", "following"]).command == {"type": "link_role", "role": "following"}
    for bad in (["link_role", "dj"], ["link_role"]):
        with pytest.raises(InvocationError):
            parse_invocation(bad)
    assert link_cli.run_clock(["extra"]) == EXIT_FAILED
    assert not hasattr(link_cli, "run_role"), "a second, HTTP-only link_role verb is back"


@pytest.mark.skipif(
    sys.platform != "darwin", reason="Link host time is mach_absolute_time (macOS only); Linux CI cannot read it"
)
def test_link_role_and_clock_reach_the_live_routes(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    # Explicitly disable the flag; the installed default may be enabled.
    monkeypatch.setattr(engine.app.state, "feature_flags", None, raising=False)
    assert main(["--lock", str(engine.lock_path), "--json", "link_clock"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    role_body = json.dumps({"role": "on_air"})
    assert (
        main(["--lock", str(engine.lock_path), "--json", "api", "POST", "/api/v1/link/role", "--json", role_body]) == 0
    )
    assert json.loads(capsys.readouterr().out)["role"] == "on_air"
    assert httpx.get(f"{engine.base_url}/api/v1/link/clock", timeout=5.0).json()["role"] == "on_air"
    assert main(["--lock", str(engine.lock_path), "--json", "link_clock"]) == 0
    clock = json.loads(capsys.readouterr().out)
    assert clock["role"] == "on_air" and clock["enabled"] is False and clock["link_now_us"] > 0


@pytest.mark.requirement("LINK-32")
@pytest.mark.skipif(
    sys.platform != "darwin", reason="networksetup and route are macOS tools; off macOS the route answers 503"
)
def test_link_transports_verb_reaches_the_live_route(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] ``opendj link_transports`` runs [then] it prints the same rows GET /link/transports answers, [else stop]."""
    _isolate_ports(tmp_path, monkeypatch)
    assert link_cli.run_transports(["extra"]) == EXIT_FAILED
    # Control: explicitly disabled is a non-zero exit naming the flag.
    monkeypatch.setattr(engine.app.state, "feature_flags", None, raising=False)
    assert main(["--lock", str(engine.lock_path), "--json", "link_transports"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    assert main(["--lock", str(engine.lock_path), "--json", "link_transports"]) == 0
    body = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in body["transports"]] == ["bridge", "wired", "wifi", "internet"]
    assert body["transports"][-1]["available"] is False
    assert main(["--lock", str(engine.lock_path), "link_transports"]) == 0
    text = capsys.readouterr().out
    assert "internet: not available" in text and "peer:" in text


def _partner_audio_payload() -> dict[str, object]:
    return {
        "intent": {"send": True, "receive": False, "gain": 1.25, "revision": 7},
        "peer_configured": True,
        "applied": {
            "send": {
                "state": "streaming",
                "connected": True,
                "reconnects": 2,
                "bitrate_kbps": 128,
                "codec": "opus",
                "relay": "worker",
                "skipped_packets": 0,
                "uncopied_packets": 0,
                "waiting_on": None,
                "error": None,
            },
            "receive": {
                "state": "playing",
                "connected": True,
                "reconnects": 1,
                "graph_reattaches": 0,
                "resyncs": 3,
                "latency_ms": 41.5,
                "applied_delay_ms": 60,
                "jitter_buffer_ms": 20,
                "jitter_target_ms": 25,
                "clock_rtt_ms": 4.2,
                "clock_offset_ms": -12.75,
                "clock_offset_jitter_ms": 0.3,
                "clock_offset_bound_ms": 2.1,
                "packet_loss_pct": 0.5,
                "packets_lost": 5,
                "packets_received": 1000,
                "concealment_events": 1,
                "level_peak_dbfs": -6.5,
                "level_rms_dbfs": -18.25,
                "gain": 1.0,
                "codec": "opus",
                "relay": "main",
                "waiting_on": "first packet",
                "notice": "buffer grew",
                "error": "decoder hiccup",
            },
        },
        "applied_note": None,
        "stale_ms": 1500,
        "applied_source": "status",
        "page_hidden": False,
        "receiving": True,
        "latency_ms": 41.5,
        "applied_delay_ms": 60,
        "packet_loss_pct": 0.5,
    }


@pytest.mark.requirement("B2BAUDIO-06")
def test_partner_audio_human_output_shows_the_audio_not_link_status(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the partner-audio answer prints Link status keys or drops latency/level/clock [then] the formatter is broken."""
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, _partner_audio_payload())
    text = capsys.readouterr().out
    for shown in (
        "send on",
        "receive off",
        "1.25",
        "paired",
        "41.5",
        "-6.5",
        "-18.25",
        "-12.75",
        "4.2",
        "0.5",
        "5 / 1000",
        "1500",
        "status",
        "[WARN] receive waiting on: first packet",
        "[WARN] receive notice: buffer grew",
        "[WARN] receive error: decoder hiccup",
    ):
        assert shown in text, f"missing {shown!r} in:\n{text}"
    for link_key in ("role:", "bpm:", "carabiner:"):
        assert link_key not in text


@pytest.mark.requirement("B2BAUDIO-06")
def test_partner_audio_without_an_applied_status_prints_the_note(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] applied is None and the note is not printed (or a bare None is) [then] the user cannot tell why."""
    payload = _partner_audio_payload() | {"applied": None, "applied_note": "page hidden, status 73 s old"}
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, payload)
    text = capsys.readouterr().out
    assert "page hidden, status 73 s old" in text
    assert "None" not in text
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, payload | {"applied_note": None})
    assert "applied: unknown (the engine gave no reason)" in capsys.readouterr().out


@pytest.mark.requirement("B2BAUDIO-06")
def test_partner_audio_missing_numbers_print_dashes_never_none(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] a missing number prints None instead of -- [then] the formatter leaks Python repr to the user."""
    payload = _partner_audio_payload()
    applied = payload["applied"]
    assert isinstance(applied, dict)
    for side in ("send", "receive"):
        applied[side] = {
            key: (None if isinstance(value, (int, float)) and not isinstance(value, bool) else value)
            for key, value in applied[side].items()
        }
        applied[side]["waiting_on"] = applied[side]["notice"] = applied[side]["error"] = None
    payload |= {"stale_ms": None, "applied_source": None, "latency_ms": None}
    payload["intent"] = {"send": None, "receive": None, "gain": None, "revision": None}
    payload["peer_configured"] = None
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, payload)
    text = capsys.readouterr().out
    assert "--" in text
    assert "None" not in text
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, {})
    assert "None" not in capsys.readouterr().out


@pytest.mark.requirement("B2BAUDIO-06")
def test_print_payload_routes_the_partner_audio_path_to_its_formatter(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] _print_payload does not dispatch PARTNER_AUDIO_PATH to _print_partner_audio [then] it prints Link status Nones."""
    seen: list[dict[str, object]] = []
    monkeypatch.setattr(link_cli, "_print_partner_audio", seen.append)
    payload = _partner_audio_payload()
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, payload)
    assert seen == [payload]


@pytest.mark.requirement("B2BAUDIO-11")
def test_partner_audio_numbers_are_never_printed_in_exponent_form(capsys: pytest.CaptureFixture[str]) -> None:
    """Two laptops' clocks were never set together: the offset between them is millions of ms."""
    payload = {
        "intent": {"send": True, "receive": True, "gain": 1.0, "revision": 3},
        "peer_configured": True,
        "stale_ms": 412,
        "applied_source": "status",
        "page_hidden": True,
        "applied": {
            "send": {"state": "idle", "connected": False},
            "receive": {
                "state": "connected",
                "connected": True,
                "clock_offset_ms": 1234567.89,
                "clock_offset_bound_ms": 0.5,
                "level_peak_dbfs": -120,
                "packets_received": 2500000,
            },
        },
    }
    link_cli._print_partner_audio(payload)
    out = capsys.readouterr().out
    assert "offset 1234567.89 ms" in out, (
        f"if a large clock offset is rounded or printed as 1.23e+06 then broken: {out}"
    )
    assert "e+" not in out and "2500000" in out
    assert "level peak -120 dBFS" in out and "bound 0.5 ms" in out and "gain 1 " in out
    assert "412 ms old, source status, page hidden" in out


@pytest.mark.requirement("B2BAUDIO-13")
@pytest.mark.requirement("B2BAUDIO-14")
@pytest.mark.requirement("B2BAUDIO-15")
@pytest.mark.requirement("B2BAUDIO-17")
@pytest.mark.requirement("B2BAUDIO-18")
@pytest.mark.requirement("B2BAUDIO-20")
@pytest.mark.requirement("B2BAUDIO-21")
@pytest.mark.requirement("B2BAUDIO-22")
def test_partner_audio_human_output_shows_the_second_round_readouts(capsys: pytest.CaptureFixture[str]) -> None:
    """[if] the adaptive delay, the late / never-arrived split, the room level, the alignment, the codec reason
    or the poll health are in the status but not in the CLI output [then] an agent reads less than the panel shows."""
    payload = _partner_audio_payload()
    payload["applied"]["receive"] |= {
        "jitter_wanted_ms": 95,
        "arrival_delay_ms": 71.25,
        "target_state": "raise",
        "network_gap_ms": 18.5,
        "packets_late": 12,
        "packets_lost_network": 3,
        "room_level_peak_dbfs": -120,
        "room_level_rms_dbfs": -120,
        "room_alignment_ms": -1.5,
        "codec_reason": "congested: dropped 40 of 562 packets in 3 s",
        "packets_discarded": 54736,
        "played_pct": 1.5,
        "output_latency_ms": 40,
        "partner_output_latency_ms": 2008,
    }
    payload["applied"]["send"] |= {
        "codec_reason": "recovered: 30 s on Opus with nothing dropped",
        "codec_changes": 2,
        "codec_clean_s": None,
        "codec_retry_after_s": 60,
        "feed_gap_ms": 10.75,
        "codec_canary": True,
        "buffered_peak_bytes": 2088,
    }
    payload["applied"]["signal"] = {
        "ok": False,
        "failures": 3,
        "failing_for_ms": 2400,
        "failures_total": 9,
        "last_error": "HTTP 502 peer_unreachable ReadTimeout",
        "door_rtt_ms": None,
    }
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, payload)
    text = capsys.readouterr().out
    for shown in (
        "wanted 95 ms",
        "slowest arrival 71.25 ms",
        "raise",
        "late 12",
        "never arrived 3",
        "dropped unplayed 54736",
        "played 1.5% of the last 5 s",
        "here 40 ms",
        "partner 2008 ms",
        "room level peak -120 dBFS",
        "room alignment -1.5 ms",
        "congested: dropped 40 of 562 packets in 3 s",
        "recovered: 30 s on Opus with nothing dropped",
        "codec changes 2",
        "feed gap 10.75 ms",
        "test load on",
        "queued peak 2088 bytes",
        "signalling: failing, 3 polls over 2400 ms",
        "ReadTimeout",
    ):
        assert shown in text, f"missing {shown!r} in:\n{text}"
    assert "None" not in text
    # An older page (none of the new fields, no signal block) prints dashes, never None, and no signalling warning.
    link_cli._print_payload(link_cli.PARTNER_AUDIO_PATH, _partner_audio_payload())
    older = capsys.readouterr().out
    assert "None" not in older and "signalling: --" in older
