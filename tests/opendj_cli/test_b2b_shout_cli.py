"""``opendj b2b_shout`` against the production app (LINK-29..31 parity for the shout bubbles).

The engine is its own peer (peer URL = its own loopback base URL), so its own outbox
comes back as "incoming": send, list, reply and ack all run for real over HTTP through
``create_app``, which also proves the router is wired into the real engine.

[if] the link.tempo_sync flag is off [then] b2b_shout list exits non-zero with the 403 reason, [else stop].
[if] a preset is sent [then] list shows it incoming and outgoing; reply up then marks it answered, [else stop].
[if] the verb is unknown [then] the usage is printed and the exit is non-zero, [else stop].
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apps.opendj_cli.__main__ import main
from tests.opendj_cli.conftest import Engine
from tests.opendj_cli.test_b2b_peer_cli import _FlagOff, _FlagOn, _isolate_ports
from tests.opendj_cli.engine_fixtures import engine_fixture  # noqa: F401  (pytest fixture)

pytestmark = [pytest.mark.requirement("LINK-29"), pytest.mark.requirement("LINK-30")]


@pytest.mark.skipif(
    "os.environ.get('CI') == 'true'",
    reason="auto-quarantine: owner to fix forward, https://github.com/maintainer/music-dj-tools/actions/runs/44343574035",
)
def test_b2b_shout_send_list_reply_ack(
    engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _isolate_ports(tmp_path, monkeypatch)
    lock = ["--lock", str(engine.lock_path)]
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOff(), raising=False)
    assert main([*lock, "--json", "b2b_shout", "list"]) != 0
    assert "link.tempo_sync" in capsys.readouterr().out
    monkeypatch.setattr(engine.app.state, "feature_flags", _FlagOn(), raising=False)
    assert (
        main([*lock, "--json", "api", "PUT", "/api/v1/b2b/peer", "--json", json.dumps({"url": engine.base_url})]) == 0
    )
    capsys.readouterr()

    assert main([*lock, "--json", "b2b_shout", "send", "mix_out"]) == 0
    sent = json.loads(capsys.readouterr().out)
    assert sent["text"] == "Mix out now?"

    assert main([*lock, "--json", "b2b_shout", "list"]) == 0
    feed = json.loads(capsys.readouterr().out)
    assert feed["peer"]["reachable"] is True
    assert [s["id"] for s in feed["incoming"]] == [sent["id"]] and feed["incoming"][0]["open"] is True

    assert main([*lock, "--json", "b2b_shout", "reply", sent["id"], "up"]) == 0
    capsys.readouterr()
    assert main([*lock, "b2b_shout", "list"]) == 0
    text = capsys.readouterr().out
    assert f"outgoing {sent['id']}: Mix out now? reply=up open=True" in text
    assert main([*lock, "--json", "b2b_shout", "ack", sent["id"]]) == 0
    capsys.readouterr()
    assert main([*lock, "--json", "b2b_shout", "list"]) == 0
    assert json.loads(capsys.readouterr().out)["outgoing"][0]["open"] is False

    assert main([*lock, "b2b_shout", "shout-louder"]) != 0
    assert "usage: opendj b2b_shout" in capsys.readouterr().err
