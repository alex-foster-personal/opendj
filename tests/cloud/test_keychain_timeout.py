"""A hung ``security`` call fails fast instead of blocking Save forever (FT-16578).

[if] ``security`` hangs on a write [then] keychain_write raises CredentialsError within the timeout, [else stop].
[if] ``security`` hangs on a read [then] keychain_read raises CredentialsError within the timeout, [else stop].
[if] a Save hits a hung Keychain [then] the route answers 503 OFFLOAD_KEYCHAIN_UNAVAILABLE, [else stop].
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.cloud import credentials
from apps.webui.server.routes import cloud_offload

pytestmark = pytest.mark.requirement("FT-16578")

TEST_TIMEOUT_S = 0.5
LIMIT_S = 5.0


@pytest.fixture
def hung_security(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A stub ``security`` that sleeps far past the test timeout; no real Keychain is touched."""
    stub = tmp_path / "security"
    stub.write_text("#!/bin/sh\nexec sleep 60\n")
    stub.chmod(0o755)
    monkeypatch.setattr(credentials, "SECURITY_BIN", str(stub))
    monkeypatch.setattr(credentials, "SECURITY_TIMEOUT_S", TEST_TIMEOUT_S)
    monkeypatch.setattr(credentials, "keychain_available", lambda: True)
    monkeypatch.setattr(credentials, "settings_path", lambda: tmp_path / "cloud-offload.json")
    monkeypatch.setenv(credentials.KEYCHAIN_SERVICE_ENV, "com.opendj.test.never-used")


def test_hung_keychain_write_fails_fast(hung_security: None) -> None:
    """[if] security hangs on a write [then] CredentialsError within the timeout, [else stop]."""
    started = time.monotonic()
    with pytest.raises(credentials.CredentialsError, match="timed out"):
        credentials.keychain_write(credentials.SECRET_ACCESS_KEY, "s3cret")
    assert time.monotonic() - started < LIMIT_S


def test_hung_keychain_read_fails_fast(hung_security: None) -> None:
    """[if] security hangs on a read [then] CredentialsError within the timeout, [else stop]."""
    started = time.monotonic()
    with pytest.raises(credentials.CredentialsError, match="timed out"):
        credentials.keychain_read(credentials.SECRET_ACCESS_KEY)
    assert time.monotonic() - started < LIMIT_S


def test_save_with_hung_keychain_answers_503(hung_security: None) -> None:
    """[if] a Save hits a hung Keychain [then] 503 OFFLOAD_KEYCHAIN_UNAVAILABLE, [else stop]."""
    app = FastAPI()
    app.include_router(cloud_offload.router, prefix="/api/v1")
    started = time.monotonic()
    with TestClient(app) as client:
        resp = client.put("/api/v1/offload/credentials", json={"secret_access_key": "s3cret"})
    assert time.monotonic() - started < LIMIT_S * 2
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "OFFLOAD_KEYCHAIN_UNAVAILABLE"
