"""Desktop sign-in handoff: ``POST /api/v1/auth/claim`` hands the session to the app, once.

Google sign-in could never finish in the desktop app: consent opens in the
system browser, the callback set the cookie THERE, and the app window polled
``/auth/me`` for three minutes without it (#14907, silver's auth_sessions).
A ``handoff`` login parks the identity at the callback; the app claims it
with ``state`` plus a ``claim_secret`` that never appears in a URL. Each test
pairs the handover with the refusal that keeps it single use and short-lived.

[if] a desktop handoff is claimed [then] the app gets the cookie once, never on replay or after expiry, [else stop].
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from apps.shared.state import db as state_db
from apps.webui.server.app import create_app
from apps.webui.server.auth import PENDING_LOGIN_TTL_SECONDS, SESSION_COOKIE_NAME
from apps.webui.server.auth_handoff import CLAIM_TTL_SECONDS, HandoffStore
from tests.webui.test_auth import FAKE_CONFIG, _identity

pytestmark = pytest.mark.requirement("PLATFORM-14965")

_ORIGIN = "http://127.0.0.1:9418"
_CLAIM = "/api/v1/auth/claim"


class _Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def state_db_path(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    state_db.open_rw(path).close()
    return path


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def client(state_db_path: Path, clock: _Clock, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("OPENDJ_GOOGLE_OAUTH_CLIENT_ID", FAKE_CONFIG.client_id)
    monkeypatch.setenv("OPENDJ_GOOGLE_OAUTH_CLIENT_SECRET", FAKE_CONFIG.client_secret)
    app = create_app(
        bind_host="127.0.0.1",
        hostname="test-host",
        port=18697,
        frontend_port=19411,
        state_db_path=str(state_db_path),
        lock_status_fn=lambda: None,
        syncthing_status_fn=lambda: None,
        mount_frontend=False,
    )
    app.state.auth_handoffs = HandoffStore(clock=clock)
    with TestClient(app) as http:
        yield http


def _start_handoff(client: TestClient) -> dict[str, str]:
    response = client.post("/api/v1/auth/login", json={"origin": _ORIGIN, "handoff": True})
    assert response.status_code == 200
    body = response.json()
    assert body["claim_secret"], "if a handoff login returns no claim secret, the app cannot claim"
    assert body["claim_secret"] not in body["authorization_url"], "the claim secret must never ride in a URL"
    return body


def _callback(client: TestClient, login: dict[str, str]):
    """The system browser's half: Google redirects it to the callback."""
    with patch("apps.webui.server.routes.auth.exchange_code", return_value=_identity()):
        return client.get(
            "/api/v1/auth/callback", params={"state": login["state"], "code": "fake"}, follow_redirects=False
        )


def _claim(client: TestClient, login: dict[str, str], **override: str):
    client.cookies.clear()
    body = {"state": login["state"], "claim_secret": login["claim_secret"], **override}
    return client.post(_CLAIM, json=body)


def _sessions(state_db_path: Path) -> int:
    conn = sqlite3.connect(state_db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0]
    finally:
        conn.close()


def test_a_finished_handoff_is_claimed_by_a_client_with_no_cookie(client: TestClient, state_db_path: Path) -> None:
    """[if] the system-browser callback succeeds [then] a cookieless claim with that state gets 200 and the cookie, [else stop]."""
    login = _start_handoff(client)
    callback = _callback(client, login)
    assert callback.status_code == 200, "the system browser should get a page, not a redirect into the SPA"
    assert SESSION_COOKIE_NAME not in callback.headers.get("set-cookie", ""), "the system browser got the session"
    assert "location" not in callback.headers
    assert _sessions(state_db_path) == 0, "if the callback mints a session, an unclaimed handoff leaves one behind"

    claimed = _claim(client, login)
    assert claimed.status_code == 200
    assert SESSION_COOKIE_NAME in claimed.headers.get("set-cookie", "")
    assert claimed.json()["signed_in"] is True
    assert client.get("/api/v1/auth/me").json()["user"]["email"] == "sub-123@example.com"
    assert _sessions(state_db_path) == 1


def test_a_second_claim_of_the_same_state_is_refused_and_plants_nothing(
    client: TestClient, state_db_path: Path
) -> None:
    """[if] the same state is claimed a second time [then] the answer is 409 and no second session is set, [else stop]."""
    login = _start_handoff(client)
    _callback(client, login)
    assert _claim(client, login).status_code == 200
    replay = _claim(client, login)
    assert replay.status_code == 409
    assert replay.json()["detail"]["code"] == "AUTH_CLAIM_USED"
    assert SESSION_COOKIE_NAME not in replay.headers.get("set-cookie", "")
    assert _sessions(state_db_path) == 1, "if a replay mints a session, the handoff is not single use"


def test_an_unknown_state_or_a_wrong_secret_is_refused(client: TestClient, state_db_path: Path) -> None:
    """[if] the state is unknown, or only the state (seen in a URL) is known [then] the claim is 404 and plants nothing, [else stop]."""
    login = _start_handoff(client)
    _callback(client, login)
    for refused in (_claim(client, login, state="never-issued"), _claim(client, login, claim_secret="guess")):
        assert refused.status_code == 404
        assert refused.json()["detail"]["code"] == "AUTH_CLAIM_UNKNOWN"
        assert SESSION_COOKIE_NAME not in refused.headers.get("set-cookie", "")
    assert _sessions(state_db_path) == 0
    assert _claim(client, login).status_code == 200, "a wrong guess must not burn the real claim"


def test_a_claim_older_than_the_pending_login_ttl_is_refused(
    client: TestClient, state_db_path: Path, clock: _Clock
) -> None:
    """[if] the state is older than PENDING_LOGIN_TTL_SECONDS, or the claim window passed [then] 410, nothing planted, [else stop]."""
    login = _start_handoff(client)
    _callback(client, login)
    clock.now += PENDING_LOGIN_TTL_SECONDS + 1
    late = _claim(client, login)
    assert late.status_code == 410
    assert late.json()["detail"]["code"] == "AUTH_CLAIM_EXPIRED"
    assert SESSION_COOKIE_NAME not in late.headers.get("set-cookie", "")

    fresh = _start_handoff(client)
    _callback(client, fresh)
    clock.now += CLAIM_TTL_SECONDS + 1
    assert _claim(client, fresh).status_code == 410, "if a finished handoff waits forever, the expiry is not short"
    assert _sessions(state_db_path) == 0


def test_a_claim_before_the_callback_says_pending(client: TestClient, state_db_path: Path) -> None:
    """[if] the app claims before consent comes back [then] it gets 202 pending and no cookie, then 200 once it lands, [else stop]."""
    login = _start_handoff(client)
    early = _claim(client, login)
    assert early.status_code == 202
    assert early.json() == {"status": "pending"}
    assert SESSION_COOKIE_NAME not in early.headers.get("set-cookie", "")
    _callback(client, login)
    assert _claim(client, login).status_code == 200


def test_a_claim_never_accepts_a_session_id_from_the_client(client: TestClient, state_db_path: Path) -> None:
    """[if] a claim body carries a session token of its own [then] it is refused as unknown input, [else stop]."""
    login = _start_handoff(client)
    _callback(client, login)
    forged = _claim(client, login, session_token="attacker-chosen")
    assert forged.status_code == 422
    assert _sessions(state_db_path) == 0


def test_no_claim_secret_or_session_token_reaches_the_log(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """[if] a handoff runs end to end [then] neither the claim secret nor the session token appears in any log line, [else stop]."""
    with caplog.at_level(logging.DEBUG):
        login = _start_handoff(client)
        _callback(client, login)
        claimed = _claim(client, login)
        _claim(client, login)
    token = claimed.cookies.get(SESSION_COOKIE_NAME)
    assert token, "the claim set no cookie to look for"
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert login["claim_secret"] not in logged
    assert token not in logged


def test_a_plain_browser_login_is_not_claimable(client: TestClient) -> None:
    """[if] a login was started without handoff [then] it returns no claim secret and cannot be claimed, [else stop]."""
    response = client.post("/api/v1/auth/login", json={"origin": _ORIGIN})
    login = response.json()
    assert login["claim_secret"] is None
    refused = _claim(client, {"state": login["state"], "claim_secret": "anything"})
    assert refused.status_code == 404
