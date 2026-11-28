"""``opendj b2b_booth`` against the production app (B2BBOOTH-18 agent parity for the shared booth).

[if] a booth verb maps to another route or body than the page's own click [then] fail
[if] a malformed verb, unit or op is sent instead of a usage error [then] fail
[if] the b2b.shared_booth flag is off [then] b2b_booth exits non-zero naming the flag, [else stop].
[if] lock-half, audio-laptop and two-outputs do not each commit as a setting op through the engine [then] fail
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from apps.b2b_booth.lease import LEASE_US
from apps.opendj_cli import b2b_booth_cli
from apps.opendj_cli.__main__ import main
from apps.webui import port_config
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("B2BBOOTH-18")]
INTENT = "/api/v1/b2b/booth/intent"


class _FlagsOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id in ("link.tempo_sync", "b2b.shared_booth")


class _BoothOff:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


@pytest.mark.parametrize(
    ("rest", "expected"),
    [
        ([], ("GET", "/api/v1/b2b/booth", None)),
        (["state"], ("GET", "/api/v1/b2b/booth", None)),
        (["start"], ("POST", "/api/v1/b2b/booth/start", {"audio_laptop": "this"})),
        (["start", "partner"], ("POST", "/api/v1/b2b/booth/start", {"audio_laptop": "partner"})),
        (["open"], ("POST", "/api/v1/b2b/booth/open", {})),
        (["open", "joiner"], ("POST", "/api/v1/b2b/booth/open", {"side": "joiner"})),
        (["close"], ("DELETE", "/api/v1/b2b/booth", None)),
        (["grab", "deck:3"], ("POST", INTENT, {"kind": "op", "op": {"op": "grab", "unit": "deck:3", "phase": "ask"}})),
        (["release", "xfader"], ("POST", INTENT, {"kind": "op", "op": {"op": "release", "unit": "xfader"}})),
        (["yield", "strip:2"], ("POST", INTENT, {"kind": "op", "op": {"op": "yield", "unit": "strip:2"}})),
        (["refuse", "deck:1"], ("POST", INTENT, {"kind": "op", "op": {"op": "refuse", "unit": "deck:1"}})),
        (["loop-off", "4"], ("POST", INTENT, {"kind": "op", "op": {"op": "loop_off", "deck": 4}})),
        (["onair", "joiner"], ("POST", INTENT, {"kind": "op", "op": {"op": "onair", "side": "joiner"}})),
        (
            ["control", "strip:2", "trim", "0.75"],
            ("POST", INTENT, {"kind": "control", "unit": "strip:2", "ctl": "trim", "value": 0.75}),
        ),
        (["op", '{"op": "end"}'], ("POST", INTENT, {"kind": "op", "op": {"op": "end"}})),
        (["lock-half", "on"], ("PUT", "/api/v1/b2b/booth/settings", {"lock_half_on_turn": True})),
        (["audio-laptop", "joiner"], ("PUT", "/api/v1/b2b/booth/settings", {"audio_laptop": "joiner"})),
        (["two-outputs", "off"], ("PUT", "/api/v1/b2b/booth/settings", {"two_outputs": False})),
        (["log", "7"], ("GET", "/api/v1/b2b/booth/log?since=7", None)),
    ],
)
def test_each_verb_maps_to_its_route(rest: list[str], expected: tuple) -> None:
    assert b2b_booth_cli.request_for(rest) == expected, f"if b2b_booth {' '.join(rest)} maps elsewhere then broken"


@pytest.mark.parametrize(
    "rest",
    [
        ["grab", "deck:9"],
        ["lock-half", "maybe"],
        ["audio-laptop", "both"],
        ["op", "{not json"],
        ["eject"],
        ["open", "host"],
        ["start", "inviter"],
        ["start", "this", "now"],
        ["loop-off", "5"],
        ["control", "strip:1", "fader", "loud"],
        ["control", "strip:1", "fader", "nan"],
        ["onair", "both"],
    ],
)
def test_malformed_verbs_are_usage_errors(rest: list[str]) -> None:
    with pytest.raises(b2b_booth_cli.BoothUsage):
        b2b_booth_cli.request_for(rest)


def test_b2b_booth_drives_the_real_routes(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MUSIC_DJ_BACKEND_PORT", str(engine.port))
    monkeypatch.setenv("MUSIC_DJ_FRONTEND_PORT", str(engine.port + 1 if engine.port < 65535 else engine.port - 1))
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    lock = ["--lock", str(engine.lock_path)]
    monkeypatch.setattr(engine.app.state, "feature_flags", _BoothOff(), raising=False)
    assert main([*lock, "b2b_booth", "state"]) != 0
    assert "b2b.shared_booth" in capsys.readouterr().out, "if the 403 does not name the flag then broken"

    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagsOn(), raising=False)
    assert main([*lock, "b2b_booth", "open", "inviter"]) != 0
    assert "no_peer" in capsys.readouterr().out, "if open with no partner to reach does not say so then broken"
    # A partner door that is not there yet: the inviter opens and decides alone until the joiner joins.
    assert main([*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", '{"url": "http://127.0.0.1:9"}']) == 0
    capsys.readouterr()
    assert main([*lock, "b2b_booth", "open", "inviter"]) == 0
    opened = json.loads(capsys.readouterr().out)
    assert (opened["side"], opened["role"], len(opened["epoch"]), opened["state"]) == (
        "inviter",
        "audio",
        16,
        "opening",
    )
    for verb in (["lock-half", "on"], ["audio-laptop", "joiner"], ["two-outputs", "on"]):
        assert main([*lock, "b2b_booth", *verb]) == 0, verb
        capsys.readouterr()
    time.sleep(LEASE_US / 1e6 + 0.05)  # no joiner renews deck:3, so its lease has lapsed by now
    assert main([*lock, "b2b_booth", "grab", "deck:3"]) == 0
    capsys.readouterr()
    assert main([*lock, "b2b_booth", "control", "strip:1", "trim", "0.5"]) == 0, "the inviter holds strip:1"
    capsys.readouterr()
    assert main([*lock, "b2b_booth", "release", "deck:4"]) != 0
    assert "not_holder" in capsys.readouterr().out, "if a refusal does not name the engine's reason then broken"
    assert main([*lock, "b2b_booth", "log"]) == 0
    committed = [item["op"] for item in json.loads(capsys.readouterr().out)["ops"]]
    assert committed == [
        {"op": "setting", "side": "inviter", "lock_half_on_turn": True},
        {"op": "setting", "side": "inviter", "audio_laptop": "joiner"},
        {"op": "setting", "side": "inviter", "two_outputs": True},
        {"op": "grab", "unit": "deck:3", "phase": "granted", "reason": "lapsed"},
    ], "if a CLI verb does not commit exactly the op the page's intent would then broken"
    assert main([*lock, "b2b_booth", "eject"]) != 0
    assert "usage: opendj b2b_booth" in capsys.readouterr().out
    assert main([*lock, "b2b_booth", "close"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "off"
