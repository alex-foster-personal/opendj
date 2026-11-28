"""LINK-90 (M-70): the DJ name this laptop shows on B2B Link.

[if] nothing is stored and MDT_B2B_MACHINE_LABEL is unset [then] GET answers the hostname with needs_name true, [else stop].
[if] a name is PUT [then] GET, the now-playing `machine` and a new shout's `from` all carry it, [else stop].
[if] MDT_B2B_MACHINE_LABEL is set [then] it wins and the answer says the stored name is overridden, [else stop].
[if] the name is empty, longer than 32 or dotted [then] 422 bad_name and nothing is stored, [else stop].
[if] DELETE /name [then] the next GET asks again, [else stop].
"""

from __future__ import annotations

import socket
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.b2b_session.b2b_name import MACHINE_LABEL_ENV, NAME_FILENAME
from apps.b2b_session.b2b_shout import ShoutOutbox
from apps.webui.server.deps import get_read_state
from apps.webui.server.routes import b2b_peer, b2b_shout

pytestmark = [pytest.mark.requirement("LINK-90")]


class _Flags:
    def enabled(self, flag_id: str) -> bool:
        return True


def _app(tmp_path: Path) -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.include_router(b2b_shout.router, prefix="/api/v1")
    app.state.feature_flags = _Flags()
    app.dependency_overrides[get_read_state] = lambda: None
    app.state.state_db_path = str(tmp_path / "state" / "state.db")
    app.state.b2b_shout_outbox = ShoutOutbox(machine="boot-name")
    app.state.ui_mirror = {"decks": {"1": {"stable_id": "sid-a", "playing": True, "title": "A"}}}
    app.state.ui_mirror_received_monotonic = time.monotonic()
    return app


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(MACHINE_LABEL_ENV, raising=False)


def test_hostname_fallback_asks_for_a_name(tmp_path: Path) -> None:
    body = TestClient(_app(tmp_path)).get("/api/v1/b2b/name").json()
    assert body == {
        "name": socket.gethostname(),
        "stored": None,
        "source": "hostname",
        "needs_name": True,
        "overridden_by_env": False,
    }


def test_put_name_reaches_get_now_playing_and_shouts(tmp_path: Path) -> None:
    app = _app(tmp_path)
    client = TestClient(app)
    saved = client.put("/api/v1/b2b/name", json={"name": "  Peter ", "source": "typed"})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "name": "Peter",
        "stored": "Peter",
        "source": "typed",
        "needs_name": False,
        "overridden_by_env": False,
    }
    assert (tmp_path / "state" / NAME_FILENAME).exists()
    assert client.get("/api/v1/b2b/name").json()["name"] == "Peter"
    assert b2b_peer._machine_label(app.state) == "Peter"
    shout = client.post("/api/v1/b2b/shout", json={"preset_id": "sick"})
    assert shout.status_code == 200, shout.text
    assert shout.json()["from"] == "Peter"
    account = client.put("/api/v1/b2b/name", json={"name": "the maintainer", "source": "account"}).json()
    assert (account["name"], account["source"]) == ("the maintainer", "account")


def test_env_label_wins_and_reports_the_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(_app(tmp_path))
    client.put("/api/v1/b2b/name", json={"name": "Peter", "source": "typed"})
    monkeypatch.setenv(MACHINE_LABEL_ENV, "Ops Laptop")
    body: dict[str, Any] = client.get("/api/v1/b2b/name").json()
    assert body == {
        "name": "Ops Laptop",
        "stored": "Peter",
        "source": "env",
        "needs_name": False,
        "overridden_by_env": True,
    }


@pytest.mark.parametrize("bad", ["", "   ", "x" * 33, "Peters-MacBook.local"])
def test_bad_names_are_422_and_not_stored(tmp_path: Path, bad: str) -> None:
    client = TestClient(_app(tmp_path))
    response = client.put("/api/v1/b2b/name", json={"name": bad, "source": "typed"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "bad_name"
    assert not (tmp_path / "state" / NAME_FILENAME).exists()
    # control: a good name in the same app is stored
    assert client.put("/api/v1/b2b/name", json={"name": "x" * 32, "source": "typed"}).status_code == 200


def test_delete_asks_again(tmp_path: Path) -> None:
    client = TestClient(_app(tmp_path))
    client.put("/api/v1/b2b/name", json={"name": "Peter", "source": "typed"})
    body = client.delete("/api/v1/b2b/name").json()
    assert (body["source"], body["needs_name"], body["stored"]) == ("hostname", True, None)


def test_no_state_dir_refuses_to_store(tmp_path: Path) -> None:
    app = _app(tmp_path)
    del app.state.state_db_path
    response = TestClient(app).put("/api/v1/b2b/name", json={"name": "Peter", "source": "typed"})
    assert response.status_code == 503 and response.json()["detail"]["code"] == "no_state_dir"
