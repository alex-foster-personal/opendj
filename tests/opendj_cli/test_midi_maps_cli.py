"""``opendj midi-maps``: installed controller maps over the daemon's MIDI routes (issue #10096).

The verbs run against a TestClient-backed daemon (the same app and data dir as
tests/webui/test_midi_maps.py), so they exercise the real routes and exit codes.

[if] a midi-maps verb does not reach its route or exit with the canonical code [then] agent parity breaks, [else stop].
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.opendj_cli import EXIT_CONFIRMED, EXIT_FAILED, midi_maps_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.api_cli import _BackendTarget
from apps.opendj_cli.helptext import LIST_VERBS_FOOTER
from apps.webui.server.app import create_app
from apps.webui.server.backend import InMemoryBackend

pytestmark = [pytest.mark.requirement("CTRL-15847")]


@pytest.fixture
def daemon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    data_dir = tmp_path / "data"
    (data_dir / "state").mkdir(parents=True)
    app = create_app(backend=InMemoryBackend(), bind_host="127.0.0.1", hostname="test-host", mount_frontend=False)
    app.state.data_dir = data_dir
    with TestClient(app, base_url="http://127.0.0.1:9") as client:
        monkeypatch.setattr(midi_maps_cli.httpx, "Client", lambda *a, **k: nullcontext(client))
        monkeypatch.setattr(
            midi_maps_cli,
            "resolve_backend_base_url",
            lambda environ=None, lock_path=None: _BackendTarget(base_url="http://127.0.0.1:9"),
        )
        yield client


def _doc(**over: Any) -> dict[str, Any]:
    cite = {"tier": "learned", "cite": "learn wizard 2026-08-29T10:00:00Z, port TestDevice", "verified": True}
    doc: dict[str, Any] = {
        "schemaVersion": 1,
        "id": "test-device",
        "vendor": "TestCo",
        "model": "TestDevice 1",
        "nameMatch": "TestDevice",
        "bindings": [
            {
                "source": {"ch": 1, "kind": "note", "id": 11},
                "action": {"type": "deck_play_toggle", "deck": 1},
                "provenance": cite,
            },
        ],
    }
    doc.update(over)
    return doc


def test_list_on_an_empty_install_says_so(daemon: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] no map is installed and midi-maps list runs [then] it exits 0 saying none, and --json is the body, [else stop]."""
    assert main(["midi-maps", "list"]) == EXIT_CONFIRMED
    assert "no controller maps are installed" in capsys.readouterr().out
    assert main(["--json", "midi-maps", "list"]) == EXIT_CONFIRMED
    assert json.loads(capsys.readouterr().out) == {"maps": []}


def test_import_then_show_and_export_round_trip(
    daemon: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] a map file is imported [then] list, show and export return the same document, [else stop]."""
    source = tmp_path / "map.json"
    source.write_text(json.dumps(_doc()), encoding="utf-8")
    assert main(["midi-maps", "import", str(source)]) == EXIT_CONFIRMED
    assert "installed test-device: TestCo TestDevice 1 (1 bindings)" in capsys.readouterr().out
    assert main(["midi-maps", "list"]) == EXIT_CONFIRMED
    listed = capsys.readouterr().out.splitlines()
    assert listed[1].split()[:6] == ["test-device", "TestCo", "TestDevice", "1", "TestDevice", "1"]
    assert main(["midi-maps", "show", "test-device"]) == EXIT_CONFIRMED
    shown = json.loads(capsys.readouterr().out)
    assert shown["nameMatch"] == "TestDevice"
    out = tmp_path / "exported.json"
    assert main(["midi-maps", "export", "test-device", "--out", str(out)]) == EXIT_CONFIRMED
    assert json.loads(out.read_text(encoding="utf-8")) == shown


def test_a_refused_map_prints_the_daemons_message_and_exits_non_zero(
    daemon: TestClient, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon refuses a map with 422 [then] the CLI prints its message and exits 1, [else stop]."""
    bad = _doc(
        bindings=[{"source": {"ch": 1, "kind": "note", "id": 11}, "action": {"type": "deck_play_toggle", "deck": 1}}]
    )
    source = tmp_path / "bad.json"
    source.write_text(json.dumps(bad), encoding="utf-8")
    assert main(["--json", "midi-maps", "import", str(source)]) == EXIT_FAILED
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "http_error"
    assert "returned 422" in error["message"]
    assert daemon.get("/api/v1/midi/maps").json() == {"maps": []}, "nothing installed"


def test_remove_then_show_is_not_found(daemon: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] an installed map is removed [then] show reports not found and exits 1, [else stop]."""
    assert daemon.put("/api/v1/midi/maps/test-device", json=_doc()).status_code == 200
    assert main(["midi-maps", "remove", "test-device"]) == EXIT_CONFIRMED
    assert "removed test-device" in capsys.readouterr().out
    assert main(["--json", "midi-maps", "show", "test-device"]) == EXIT_FAILED
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "not_found"


def test_catalog_and_usage(daemon: TestClient, capsys: pytest.CaptureFixture[str]) -> None:
    """[if] midi-maps catalog runs or a verb is unknown [then] the catalog prints with grades and a bad verb exits 1, [else stop]."""
    assert main(["--json", "midi-maps", "catalog", "--q", "zzz-no-such-device"]) == EXIT_CONFIRMED
    body = json.loads(capsys.readouterr().out)
    assert body["devices"] == [] and isinstance(body["counts"], dict)
    assert main(["midi-maps", "frobnicate"]) == EXIT_FAILED
    assert "opendj midi-maps export <id> --out FILE" in LIST_VERBS_FOOTER
