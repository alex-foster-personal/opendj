"""``opendj b2b_usb`` against the production app (VUSB-08 agent parity for the virtual USB).

The engine is its own peer here (peer URL = its own loopback base URL), so the lender
export, the borrower routes and the CLI all run for real over HTTP.

[if] the link.tempo_sync flag is off [then] b2b_usb shares exits non-zero naming the flag, [else stop].
[if] no peer is set [then] b2b_usb peer exits non-zero naming no_peer_url, [else stop].
[if] a playlist is lent [then] b2b_usb peer and library show it as the peer stick, [else stop].
[if] the subcommand is unknown [then] it exits non-zero with the usage line, [else stop].
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from apps.b2b_session.peer_usb_cache import DOWNLOAD_DEADLINE_S
from apps.opendj_cli import b2b_usb_cli
from apps.opendj_cli.__main__ import main
from apps.webui import port_config
from apps.webui.server.backend import Playlist, Track
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("VUSB-08")]

SID = "d" * 40


class _FlagOff:
    """Every flag off: ``link.tempo_sync`` now ships on by default, so the control pins it off."""

    def enabled(self, flag_id: str) -> bool:
        return False


class _FlagOn:
    def enabled(self, flag_id: str) -> bool:
        return flag_id == "link.tempo_sync"


def _out(capsys: pytest.CaptureFixture[str]) -> dict:
    text = capsys.readouterr().out
    return json.loads(text[: text.rindex("}") + 1]) if text.strip().startswith("{") else {"raw": text}


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_usb_drives_lending_and_the_peer_stick(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Pin the CLI to this engine through the environment, which outranks a worktree's root
    # .env: patching WEBUI_ENV_FILE does not reach resolve_ports' already-bound default.
    monkeypatch.setenv("MUSIC_DJ_BACKEND_PORT", str(engine.port))
    monkeypatch.setenv("MUSIC_DJ_FRONTEND_PORT", str(engine.port + 1 if engine.port < 65535 else engine.port - 1))
    monkeypatch.delenv("MDT_B2B_PEER_URL", raising=False)
    monkeypatch.setenv("MDT_B2B_MACHINE_LABEL", "cli-fixture-mac")
    monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    monkeypatch.setattr(engine.app.state, "state_db_path", str(data_dir / "state" / "state.db"), raising=False)
    monkeypatch.setattr(engine.app.state, "analysis_db_path", data_dir / "state" / "absent.db", raising=False)
    backend = engine.app.state.backend
    backend.seed_track(Track(stable_id=SID, title="CLI Lent", bpm=126.0, key="9A"))
    backend.seed_playlist(Playlist(playlist_id="pl-cli", name="CLI Crate", items=[SID]))
    lock = ["--lock", str(engine.lock_path)]

    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main([*lock, "b2b_usb", "shares"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)

    assert main([*lock, "b2b_usb", "peer"]) != 0
    no_peer = json.loads(capsys.readouterr().out)  # exactly one JSON document, or this raises
    assert no_peer["error"]["code"] == "no_peer_url" and no_peer["answer"]["volumes"] == []
    assert main([*lock, "b2b_usb", "library"]) != 0
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "no_peer_url"
    assert (
        main([*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", json.dumps({"url": engine.base_url})]) == 0
    )
    capsys.readouterr()

    assert main([*lock, "b2b_usb", "share", "pl-cli"]) == 0
    assert [s["name"] for s in _out(capsys)["shares"]] == ["CLI Crate"]
    assert (data_dir / "state" / "peer-usb-shares.json").is_file()

    assert main([*lock, "b2b_usb", "peer"]) == 0
    volume = _out(capsys)["volumes"][0]
    assert (volume["name"], volume["tracks"]) == ("cli-fixture-mac", 1)

    assert main([*lock, "b2b_usb", "library"]) == 0
    library = _out(capsys)
    assert library["playlists"][0]["name"] == "CLI Crate"
    assert library["tracks"][0]["id"] == f"usb-peer-{volume['lender_id']}-{SID}"
    assert (library["tracks"][0]["bpm"], library["tracks"][0]["key"]) == (126.0, "9A")

    assert main([*lock, "b2b_usb", "cache"]) == 0
    assert _out(capsys)["entries"] == 0

    assert main([*lock, "b2b_usb", "unshare", "pl-cli"]) == 0
    assert _out(capsys)["shares"] == []
    assert main([*lock, "b2b_usb", "unshare", "pl-cli"]) != 0
    assert "VUSB_NOT_SHARED" in capsys.readouterr().out

    assert main([*lock, "b2b_usb", "eject"]) != 0
    assert "usage: opendj b2b_usb" in capsys.readouterr().out


# - [if] a 2xx non-JSON answer is wrapped as {"raw": ...} [then] the CLI exits 0 on a
#   broken route contract
def test_a_2xx_answer_that_is_not_json_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = {
        "/api/v1/b2b/usb/cache": (b"<html>not json</html>", "text/html"),
        "/api/v1/b2b/usb/shares": (b'{"shares": []}', "application/json"),
    }

    class Engine(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            payload, kind = body[self.path]
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # The CLI's own port resolution, pointed at this engine stand-in through the same
        # environment the full CLI test uses (no resolver is replaced).
        port = int(server.server_address[1])
        monkeypatch.setenv("MUSIC_DJ_BACKEND_PORT", str(port))
        monkeypatch.setenv("MUSIC_DJ_FRONTEND_PORT", str(port + 1 if port < 65535 else port - 1))
        monkeypatch.setattr(port_config, "WEBUI_ENV_FILE", tmp_path / "no.env")
        assert b2b_usb_cli.run(["cache"]) != 0
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "not_json"
        assert b2b_usb_cli.run(["shares"]) == 0  # control: a JSON answer still passes
        assert json.loads(capsys.readouterr().out) == {"shares": []}
    finally:
        server.shutdown()
        server.server_close()


def test_fetch_outlasts_the_engines_transfer_deadline() -> None:
    assert b2b_usb_cli.FETCH_TIMEOUT_S > DOWNLOAD_DEADLINE_S
