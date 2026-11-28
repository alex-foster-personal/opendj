"""``opendj b2b_room`` against the production app, with the peer read through a real B2B door.

The engine is its own peer: its peer URL is a real ``b2b_door.Door`` (token-guarded) that
forwards the paired ``GET /api/v1/b2b/now-playing`` to the same loopback engine, so the
``room`` field crosses the door exactly as it does between two laptops.

[if] speakers are set off through the CLI [then] the choice is stored off, and GET /b2b/speakers says converged once the page applies it, [else stop].
[if] the page applied off and the door carries the peer's off [then] room is none, silent_room, [else stop].
[if] both sides play [then] room is both, double_audio, [else stop].
[if] the door refuses the token [then] the peer side is unknown, never a guessed side, [else stop].
[if] no peer is configured [then] the peer side is absent, and the room is unknown until this laptop's page applies, then this_laptop, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from typing import Any

import pytest

from apps.b2b_pairing.b2b_door import Door
from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [
    pytest.mark.requirement("B2BROOM-01"),
    pytest.mark.requirement("B2BROOM-02"),
    pytest.mark.requirement("B2BROOM-03"),
]

TOKEN = "room-test-token"


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


class _PairedHost:
    device_id = "dev-room"
    label = "Room Test"
    nearby = None
    relay = None

    def paired_token(self) -> str | None:
        return TOKEN

    def invite_open(self) -> bool:
        return False

    def pair_start(self, body: dict[str, Any], source_ip: str) -> dict[str, Any]:
        raise AssertionError("no pairing in this test")

    def pair_finish(self, body: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("no pairing in this test")


@pytest.fixture
def door(engine: Engine) -> Iterator[Door]:
    served = Door(_PairedHost(), lambda: engine.base_url, 0, bind="127.0.0.1")
    try:
        yield served
    finally:
        served.stop()


def _isolate_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.delenv("MDT_B2B_PEER_URL", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")


def _isolate_store(engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The Speakers store lives next to state.db; point it at tmp so the repo's data dir is never written."""
    db = tmp_path / "state" / "state.db"
    monkeypatch.setattr(engine.app.state, "state_db_path", str(db))
    return db.parent / "b2b-speakers.json"


def _publish(engine: Engine, speakers_on: bool) -> None:
    engine.app.state.ui_mirror = {"decks": {}, "room_output": {"speakers_on": speakers_on, "room_path": "room_only"}}
    engine.app.state.ui_mirror_received_monotonic = monotonic()


def _json(capsys: pytest.CaptureFixture[str], argv: list[str]) -> dict[str, Any]:
    assert main(argv) == 0, capsys.readouterr()
    return json.loads(capsys.readouterr().out)


def test_speakers_switch_round_trips_and_the_room_crosses_the_door(
    engine: Engine, door: Door, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    store = _isolate_store(engine, tmp_path, monkeypatch)
    lock = ["--lock", str(engine.lock_path)]
    # Solo: no flag, no peer. Speakers default on (unset), page not open yet.
    solo = _json(capsys, [*lock, "--json", "b2b_room"])
    assert (solo["peer"]["speakers_on"], solo["room"]) == ("absent", "unknown")
    assert (solo["local"]["speakers_on"], solo["local"]["source"], solo["local"]["applied"]) == (True, "unset", None)
    _publish(engine, True)
    assert _json(capsys, [*lock, "--json", "b2b_room"])["room"] == "this_laptop"

    off = _json(capsys, [*lock, "--json", "b2b_room", "speakers", "off"])
    assert (off["speakers_on"], off["source"], off["converged"]) == (False, "stored", False)
    assert json.loads(store.read_text(encoding="utf-8"))["speakers_on"] is False
    _publish(engine, False)
    assert _json(capsys, [*lock, "--json", "api", "GET", "/api/v1/b2b/speakers"])["converged"] is True

    # Paired through the real door: the peer's room field is this engine's mirror, carried over the door.
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    body = json.dumps({"url": f"http://127.0.0.1:{door.port}", "token": TOKEN})
    _json(capsys, [*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", body])
    none = _json(capsys, [*lock, "--json", "b2b_room"])
    assert none["peer"]["room"] == {"speakers_on": False, "room_path": "room_only"}
    assert (none["room"], none["warning"]["code"]) == ("none", "silent_room")
    _publish(engine, True)
    both = _json(capsys, [*lock, "--json", "b2b_room"])
    assert (both["peer"]["speakers_on"], both["room"], both["warning"]["code"]) == (True, "both", "double_audio")
    assert main([*lock, "b2b_room"]) == 0
    assert "[WARN] double_audio" in capsys.readouterr().out

    # Control: a wrong token is refused at the door, and the peer side becomes unknown, not a side.
    body = json.dumps({"url": f"http://127.0.0.1:{door.port}", "token": "wrong"})
    _json(capsys, [*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", body])
    refused = _json(capsys, [*lock, "--json", "b2b_room"])
    assert (refused["peer"]["speakers_on"], refused["peer"]["reason"], refused["room"]) == (
        None,
        "peer_refused",
        "unknown",
    )


@pytest.mark.requirement("B2BROOM-05")
def test_speakers_unset_clears_the_stored_choice(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] `b2b_room speakers unset` does not remove the stored choice [then] `source` can never go back to `unset`."""
    _isolate_ports(tmp_path, monkeypatch)
    store = _isolate_store(engine, tmp_path, monkeypatch)
    lock = ["--lock", str(engine.lock_path)]
    off = _json(capsys, [*lock, "--json", "b2b_room", "speakers", "off"])
    assert (off["speakers_on"], off["source"]) == (False, "stored") and store.exists()
    cleared = _json(capsys, [*lock, "--json", "b2b_room", "speakers", "unset"])
    assert (cleared["speakers_on"], cleared["source"], cleared["cleared"]) == (True, "unset", True)
    assert not store.exists(), "if the store file survives an unset then the choice comes back on the next read"
    again = _json(capsys, [*lock, "--json", "b2b_room", "speakers", "unset"])
    assert (again["source"], again["cleared"]) == ("unset", False)
    assert main([*lock, "b2b_room", "speakers", "unset"]) == 0
    assert "speakers: on (unset)" in capsys.readouterr().out


def test_usage_is_refused(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    assert main(["--lock", str(engine.lock_path), "b2b_room", "speakers", "maybe"]) != 0
    assert "b2b_room speakers on|off" in capsys.readouterr().err
