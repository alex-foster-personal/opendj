"""``opendj b2b_pair`` (B2BPAIR-01..03 CLI parity) against the real engine.

[if] b2b_pair status does not answer the pairing route [then] fail
[if] b2b_pair accept with a malformed code exits 0 or loses the bad_code_format reason [then] fail
[if] b2b_pair takes an unknown action silently [then] fail
[if] b2b_pair accept or invite times out at 3 s while the engine is still browsing Bonjour [then] fail
[if] b2b_pair status has no device_id [then] fail
[if] b2b_pair runs against the real engine [then] status, accept and invite answer with named reasons, [else stop]
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from apps.opendj_cli import EXIT_FAILED
from apps.opendj_cli.__main__ import main
from tests.opendj_cli.b2b_support import assert_bonjour_unavailable_here
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = pytest.mark.requirement("B2BPAIR-04")


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def _isolate_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A worktree .env port claim must not win over --lock (it would reach a dev engine)."""
    from apps.webui import port_config

    monkeypatch.delenv("MUSIC_DJ_BACKEND_PORT", raising=False)
    monkeypatch.delenv("MUSIC_DJ_FRONTEND_PORT", raising=False)
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")


def test_b2b_pair_status_accept_and_usage(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    lock = ["--lock", str(engine.lock_path), "--json"]
    assert main([*lock, "b2b_pair", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["paired"] is False
    assert main([*lock, "b2b_pair", "accept", "abc"]) != 0
    assert "bad_code_format" in capsys.readouterr().out
    assert main([*lock, "b2b_pair", "pair-now"]) == EXIT_FAILED
    assert "usage" in capsys.readouterr().out


@pytest.mark.requirement("B2BPAIR-05")
def test_pair_accept_and_invite_wait_as_long_as_the_mcp_tool() -> None:
    """[if] accept or invite keeps the 3 s read timeout (accept browses Bonjour ~3 s) [then] fail.

    The live wrong-code run is in tests/webui/test_b2b_pairing_two_engines.py; this pins the
    parity with the MCP tool and that only the two network verbs were widened."""
    from apps.opendj_cli import link_cli, mcp_b2b_tools

    assert set(link_cli.PAIR_TIMEOUTS_S) == set(link_cli.PAIR_ROUTES)
    for verb in ("accept", "invite"):
        assert link_cli.PAIR_TIMEOUTS_S[verb] == mcp_b2b_tools.REQUEST_TIMEOUT_S, verb
    for verb in ("status", "cancel", "forget"):
        assert link_cli.PAIR_TIMEOUTS_S[verb] == link_cli.REQUEST_TIMEOUT_S, f"{verb}: not a global bump"


@pytest.mark.requirement("B2BPAIR-06")
def test_pairing_status_names_this_engines_device_id(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] GET /api/v1/b2b/pairing has no stable device id (M-72 take-over tie-break) [then] fail."""
    _isolate_ports(tmp_path, monkeypatch)
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    lock = ["--lock", str(engine.lock_path), "--json"]
    ids = []
    for _ in range(2):
        assert main([*lock, "b2b_pair", "status"]) == 0
        ids.append(json.loads(capsys.readouterr().out)["device_id"])
    assert isinstance(ids[0], str) and len(ids[0]) == 32 and int(ids[0], 16) >= 0, ids
    assert ids[0] == ids[1], "the id must not change between reads"


@pytest.mark.requirement("B2BPAIR-07")
def test_accepting_this_laptops_own_invite_code_says_so_and_spends_no_try(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] accepting the code this laptop is showing reads "no Open DJ found" or spends a try [then] fail.
    [if] a different code is also refused as own_invite_code (no network path) [then] fail."""
    import secrets

    from apps.b2b_pairing import b2b_service

    _isolate_ports(tmp_path, monkeypatch)
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    monkeypatch.setenv("MDT_B2B_MDNS_TYPE", f"_odjt{secrets.token_hex(3)}._tcp")
    lock = ["--lock", str(engine.lock_path), "--json"]
    opened = main([*lock, "b2b_pair", "invite"])
    invite = json.loads(capsys.readouterr().out)
    if opened != 0:  # no Bonjour advert here, so no invite to hold: B2BPAIR-09 names why
        assert_bonjour_unavailable_here(invite["detail"]["code"], invite["detail"]["message"])
        return
    code = invite["code"]
    try:
        # Typed the way a DJ pastes it: lower case, a space for the dash.
        assert main([*lock, "b2b_pair", "accept", code.lower().replace("-", " ")]) != 0
        refused = json.loads(capsys.readouterr().out)
        assert refused["detail"]["code"] == "own_invite_code", refused
        assert refused["detail"]["message"] == b2b_service.OWN_INVITE_CODE_MESSAGE
        page_copy = (
            Path(__file__).resolve().parents[2] / "apps/webui/frontend/src/lib/components/rb/link/b2b-pairing-view.ts"
        )
        message = re.search(r'own_invite_code:\s*("(?:[^"\\]|\\.)*")', page_copy.read_text(encoding="utf-8"))
        assert message is not None, "own-invite page copy is missing"
        assert json.loads(message[1]) == b2b_service.OWN_INVITE_CODE_MESSAGE, "engine and page copy differ"
        assert main([*lock, "b2b_pair", "status"]) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["invite"]["attempts_left"] == invite["attempts_left"] == 5, status
        assert status["paired"] is False

        # Control: a different code is not this laptop's, so it goes to the network path.
        other = "222-222" if code != "222-222" else "333-333"
        assert main([*lock, "b2b_pair", "accept", other]) != 0
        network = json.loads(capsys.readouterr().out)
        assert network["detail"]["code"] != "own_invite_code", network
        assert network["detail"]["code"] in ("no_inviter_found", "wrong_code", "peer_unreachable"), network
    finally:
        assert main([*lock, "b2b_pair", "cancel"]) == 0
        capsys.readouterr()
