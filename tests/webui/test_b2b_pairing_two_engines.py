"""B2BPAIR-01..03 acceptance: two REAL engines on this Mac pair with one short code.

Each engine is ``python -m apps.engine_core serve`` on its own hand-picked port with its own
temp data dir (a copy of ``$MDT_B2B_TEST_FIXTURE`` when set, else an empty dir) and
``link.tempo_sync`` on. Discovery is real Bonjour through ``/usr/bin/dns-sd`` on a random
service type, so neither a real B2B pair on this LAN nor another run can see these invites.
Nothing is mocked: the PEER fetch runs over the paired LAN door with the paired token.

- [if] B accepts A's code and either side cannot read the other's now-playing [then] fail
- [if] a wrong code pairs, or does not spend one of A's attempts [then] fail
- [if] ``opendj b2b_pair accept`` with a wrong code prints a timeout instead of ``wrong_code`` [then] fail
- [if] B forgets after an engine restart and still reads A, or B's pairing is lost on restart [then] fail
- [if] B types A's code [then] both pair, read each other's now-playing and survive a restart, [else stop]
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

pytestmark = [
    pytest.mark.requirement("B2BPAIR-01"),
    pytest.mark.requirement("B2BPAIR-02"),
    pytest.mark.requirement("B2BPAIR-03"),
    pytest.mark.requirement("B2BPAIR-05"),
    pytest.mark.skipif(
        not Path("/usr/bin/dns-sd").exists(),
        reason="UNAVAILABLE: no /usr/bin/dns-sd (Bonjour) here, so LAN pairing cannot be exercised. Not a pass.",
    ),
]

#: Optional library fixture to copy into each engine's data dir; unset = an empty data dir.
FIXTURE_ENV = "MDT_B2B_TEST_FIXTURE"
BOOT_BUDGET_S = 90.0
REPO = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class EngineProc:
    name: str
    data_dir: Path
    port: int
    door_port: int
    env: dict[str, str]
    proc: subprocess.Popen[bytes] | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        log = (self.data_dir.parent / f"{self.name}.log").open("ab")
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "apps.engine_core",
                "serve",
                "--data-dir",
                str(self.data_dir),
                "--port",
                str(self.port),
            ],
            cwd=REPO,
            env=self.env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + BOOT_BUDGET_S
        while time.monotonic() < deadline:
            assert self.proc.poll() is None, f"engine {self.name} died on boot; see {log.name}"
            try:
                if httpx.get(f"{self.base}/api/v1/health", timeout=1.0).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise AssertionError(f"engine {self.name} did not answer /health within {BOOT_BUDGET_S}s")

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def api(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 20.0) -> httpx.Response:
        return httpx.request(method, f"{self.base}/api/v1{path}", json=body, timeout=timeout)

    def publish_deck(self, title: str) -> None:
        deck = {
            "stable_id": f"sid-{self.name}",
            "title": title,
            "artist": "Fixture",
            "key": "8A",
            "bpm": 124.0,
            "effective_bpm": 124.0,
            "position": {"ms": 1000, "bars_beats": "1.3", "phrase": 1},
            "playing": True,
            "duration_ms": 200_000,
            "beat_at_position": 2.0,
        }
        response = self.api("PUT", "/state/ui-mirror", {"master_deck": 1, "decks": {"1": deck}})
        assert response.status_code == 202, response.text


def _make_engine(root: Path, name: str, stype: str) -> EngineProc:
    data_dir = root / name
    fixture = os.environ.get(FIXTURE_ENV)
    if fixture:
        shutil.copytree(fixture, data_dir, ignore=shutil.ignore_patterns("stems*", "local-waveform-cache"))
    else:
        data_dir.mkdir(parents=True)
    (data_dir / "feature-flags.json").write_text(json.dumps({"link.tempo_sync": True}))
    door_port = _free_port()
    env = {
        **{
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("MDT_B2B_", "MDT_FEATURE_FLAGS", "MDT_BUILD_PROFILE"))
        },
        "AF_SERVICE_ID": f"com.opendj.invite-test.{name}",
        "MDT_B2B_MDNS_TYPE": stype,
        "MDT_B2B_DOOR_PORT": str(door_port),
        "MDT_B2B_MACHINE_LABEL": f"Laptop {name.upper()}",
    }
    return EngineProc(name, data_dir, _free_port(), door_port, env)


@pytest.fixture(scope="module")
def engines(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[EngineProc, EngineProc]]:
    root = tmp_path_factory.mktemp("b2b-invite")
    stype = f"_odjt{secrets.token_hex(3)}._tcp"
    a, b = _make_engine(root, "a", stype), _make_engine(root, "b", stype)
    try:
        a.start()
        b.start()
        yield a, b
    finally:
        a.stop()
        b.stop()


def _cli(engine: EngineProc, *argv: str) -> subprocess.CompletedProcess[str]:
    """``opendj --json <argv>`` against ``engine``, as an operator runs it."""
    env = {**engine.env, "MUSIC_DJ_BACKEND_PORT": str(engine.port), "MUSIC_DJ_FRONTEND_PORT": str(_free_port())}
    return subprocess.run(
        [sys.executable, "-m", "apps.opendj_cli", "--json", *argv],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )


def _peer_title(engine: EngineProc) -> str:
    response = engine.api("GET", "/b2b/peer/now-playing")
    assert response.status_code == 200, f"{engine.name}: {response.text}"
    return str(response.json()["peer"]["decks"][0]["title"])


def test_wrong_code_refused_then_right_code_pairs_and_each_reads_the_other(
    engines: tuple[EngineProc, EngineProc],
) -> None:
    a, b = engines
    a.publish_deck("Track On A")
    b.publish_deck("Track On B")
    assert a.api("GET", "/b2b/pairing").json()["paired"] is False

    invite = a.api("POST", "/b2b/invite")
    assert invite.status_code == 200, invite.text
    code = invite.json()["code"]
    assert invite.json()["attempts_left"] == 5
    assert "expires_in_s" not in invite.json(), "B2BPAIR-08: an invite has no timer"

    # B2BPAIR-07: A typing its OWN code is told so, before any network work, and spends no try.
    own = a.api("POST", "/b2b/accept", {"code": code})
    assert own.status_code == 409 and own.json()["detail"]["code"] == "own_invite_code", own.text
    assert a.api("GET", "/b2b/pairing").json()["invite"]["attempts_left"] == 5

    wrong = "222-222" if code != "222-222" else "333-333"
    refused = b.api("POST", "/b2b/accept", {"code": wrong})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "wrong_code"
    assert a.api("GET", "/b2b/pairing").json()["invite"]["attempts_left"] == 4
    assert b.api("GET", "/b2b/pairing").json()["paired"] is False

    # B2BPAIR-05: the CLI's accept waits out the Bonjour browse (about 3 s) and prints the
    # server's own refusal, never its own `request_failed: timed out`.
    wrong_cli = "444-444" if code != "444-444" else "555-555"
    cli = _cli(b, "b2b_pair", "accept", wrong_cli)
    assert "timed out" not in cli.stdout + cli.stderr, (
        f"CLI gave up before the engine answered: {cli.stdout}{cli.stderr}"
    )
    assert cli.returncode != 0, cli.stdout
    assert json.loads(cli.stdout)["detail"]["code"] == "wrong_code", cli.stdout + cli.stderr
    assert a.api("GET", "/b2b/pairing").json()["invite"]["attempts_left"] == 3

    # M-72: each engine names its own pairing device id, distinct and stable, for the take-over tie-break.
    ids = [e.api("GET", "/b2b/pairing").json()["device_id"] for e in (a, b, a)]
    assert all(isinstance(i, str) and len(i) == 32 for i in ids), ids
    assert ids[0] == ids[2] and ids[0] != ids[1], ids

    malformed = b.api("POST", "/b2b/accept", {"code": "abc"})
    assert malformed.status_code == 422 and malformed.json()["detail"]["code"] == "bad_code_format"

    accepted = b.api("POST", "/b2b/accept", {"code": code.lower().replace("-", " ")})
    assert accepted.status_code == 200, accepted.text
    status_b = accepted.json()
    assert status_b["paired"] is True and status_b["role"] == "joiner" and status_b["peer_label"] == "Laptop A"
    assert status_b["selected_path"] in ("bridge", "wired", "wifi"), status_b
    # On ONE Mac the live route to our own address is loopback, so the honest live path is
    # unknown (None) with a reason; on two laptops it is the LINK PATHS kind.
    assert status_b["path_reason"], status_b
    status_a = a.api("GET", "/b2b/pairing").json()
    assert status_a["paired"] is True and status_a["role"] == "inviter" and status_a["peer_label"] == "Laptop B"
    assert status_a["invite"] is None, "if the invite is still open after pairing then a second laptop can pair"

    # Over the paired LAN doors, each engine reads the other's decks.
    assert _peer_title(b) == "Track On A"
    assert _peer_title(a) == "Track On B"
    # The peer config the PEER row, shouts and LINK PATHS read now comes from the pairing.
    assert b.api("GET", "/b2b/peer").json()["source"] == "paired"
    transports = b.api("GET", "/link/transports").json()
    assert transports["peer"]["kind"] == status_b["path"]

    # A closed invite cannot be reused.
    again = b.api("POST", "/b2b/accept", {"code": code})
    assert again.status_code == 404 and again.json()["detail"]["code"] == "no_inviter_found", again.text


def test_pairing_survives_an_engine_restart_then_forget_revokes_it(engines: tuple[EngineProc, EngineProc]) -> None:
    a, b = engines
    assert b.api("GET", "/b2b/pairing").json()["paired"] is True, "runs after the pairing test"
    b.stop()
    b.start()
    b.publish_deck("Track On B After Restart")
    status_b = b.api("GET", "/b2b/pairing").json()
    assert status_b["paired"] is True and status_b["door"]["running"] is True, status_b
    assert status_b["door"]["port"] == b.door_port
    assert _peer_title(b) == "Track On A"
    assert _peer_title(a) == "Track On B After Restart"

    forgot = b.api("DELETE", "/b2b/pairing")
    assert forgot.status_code == 200 and forgot.json()["paired"] is False
    assert not (b.data_dir / "state" / "b2b-pairing.json").exists()
    no_peer = b.api("GET", "/b2b/peer/now-playing")
    assert no_peer.status_code == 409 and no_peer.json()["detail"]["code"] == "no_peer_url"
    # B's door no longer honors the old token: A is refused.
    refused = a.api("GET", "/b2b/peer/now-playing")
    assert refused.status_code == 502, refused.text
    assert refused.json()["detail"]["code"] in ("peer_refused", "peer_unreachable")
    a.api("DELETE", "/b2b/pairing")
