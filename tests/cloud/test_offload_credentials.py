"""Cloud offload credentials set inside the app (OFFLOAD-16557).

A Finder-launched app has no Doppler env, so the owner got "Cloud offload is not
set up on this machine" with nowhere to set it. Fields now resolve app settings,
then Keychain, then env, per field; the secret lives only in the Keychain.

[if] a field is in settings, the Keychain and env [then] settings wins, then the Keychain, then env, [else stop].
[if] the secret is stored [then] it never reaches the settings file, a GET, a repr, a log or argv, [else stop].
[if] ``opendj cloud configure --secret-stdin`` runs [then] the secret is read from stdin into the PUT body, [else stop].
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.cloud import credentials
from apps.cloud.config import CloudConfig
from apps.opendj_cli import cloud_cli
from apps.webui.server.routes import cloud_offload

pytestmark = pytest.mark.requirement("OFFLOAD-16557")

SECRET = "r2-secret-that-must-never-be-echoed"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, str]:
    """A tmp settings file and an in-memory Keychain; env cleared of every field."""
    keychain: dict[str, str] = {}
    monkeypatch.setattr(credentials, "settings_path", lambda: tmp_path / "cloud-offload.json")
    monkeypatch.setattr(credentials, "keychain_available", lambda: True)
    monkeypatch.setattr(credentials, "keychain_read", keychain.get)
    monkeypatch.setattr(credentials, "keychain_write", lambda name, value: keychain.__setitem__(name, value.strip()))
    for name in credentials.FIELDS:
        monkeypatch.delenv(name, raising=False)
    return keychain


@pytest.fixture
def http(store: dict[str, str]) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(cloud_offload.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client


def test_precedence_is_settings_then_keychain_then_env_per_field(
    store: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] a field is set in several places [then] settings beats Keychain beats env, field by field, [else stop]."""
    monkeypatch.setenv("R2_ACCOUNT_ID", "env-acct")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "env-key")
    monkeypatch.setenv("MUSIC_DJ_AUDIO_BUCKET", "env-bucket")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "env-secret")
    store["R2_ACCESS_KEY_ID"] = "kc-key"
    store["R2_ACCOUNT_ID"] = "kc-acct"
    credentials.update(account_id="set-acct")
    res = credentials.resolve()
    assert res.values["R2_ACCOUNT_ID"] == "set-acct" and res.sources["R2_ACCOUNT_ID"] == "settings"
    assert res.values["R2_ACCESS_KEY_ID"] == "kc-key" and res.sources["R2_ACCESS_KEY_ID"] == "keychain"
    assert res.values["MUSIC_DJ_AUDIO_BUCKET"] == "env-bucket" and res.sources["MUSIC_DJ_AUDIO_BUCKET"] == "env"
    assert res.sources["R2_SECRET_ACCESS_KEY"] == "env"
    store["R2_SECRET_ACCESS_KEY"] = SECRET
    cfg = credentials.load_config()
    assert (cfg.r2_account_id, cfg.r2_access_key_id, cfg.audio_bucket) == ("set-acct", "kc-key", "env-bucket")
    assert cfg.r2_secret_access_key == SECRET, "if the Keychain secret loses to env, the app setting is ignored"


def test_missing_vars_reads_settings_and_keychain(store: dict[str, str]) -> None:
    """[if] fields are set only in the app [then] missing_vars reports nothing missing, [else stop]."""
    assert credentials.missing() == ["R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"]
    credentials.update(account_id="a", access_key_id="k", secret_access_key=SECRET)
    assert credentials.missing() == []


def test_secret_never_in_settings_get_repr_or_logs(
    http: TestClient, store: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    """[if] the secret is PUT [then] it is in the Keychain only, never the file, a response, a repr or a log, [else stop]."""
    caplog.set_level(logging.DEBUG)
    put = http.put(
        "/api/v1/offload/credentials",
        json={"account_id": "acct", "access_key_id": "AKID1234", "bucket": "b1", "secret_access_key": SECRET},
    )
    assert put.status_code == 200, put.text
    assert store["R2_SECRET_ACCESS_KEY"] == SECRET
    stored = json.loads(credentials.settings_path().read_text())
    assert stored == {"account_id": "acct", "access_key_id": "AKID1234", "bucket": "b1"}
    get = http.get("/api/v1/offload/credentials")
    fields = get.json()["fields"]
    assert fields["R2_SECRET_ACCESS_KEY"] == {"source": "keychain", "set": True}
    assert fields["MUSIC_DJ_AUDIO_BUCKET"]["value"] == "b1"
    config = http.get("/api/v1/offload/config")
    assert config.json() == {"configured": True, "missing": []}
    for text in (put.text, get.text, config.text, repr(credentials.load_config()), caplog.text):
        assert SECRET not in text, "if the secret reaches a response, repr or log, it leaks"


def test_put_without_secret_keeps_it_and_updates_bucket(http: TestClient, store: dict[str, str]) -> None:
    """[if] only the bucket is PUT [then] the stored secret stays, [else stop]."""
    store["R2_SECRET_ACCESS_KEY"] = SECRET
    assert http.put("/api/v1/offload/credentials", json={"bucket": "b2"}).status_code == 200
    assert store["R2_SECRET_ACCESS_KEY"] == SECRET
    assert credentials.read_settings() == {"bucket": "b2"}
    assert http.put("/api/v1/offload/credentials", json={"secret_access_key": "  "}).status_code == 400


def test_test_route_names_the_error(http: TestClient, store: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the probe is refused [then] the test route answers ok false with the named error, [else stop]."""
    assert http.post("/api/v1/offload/credentials/test").json()["ok"] is False
    credentials.update(account_id="a", access_key_id="k", bucket="b3", secret_access_key=SECRET)

    def refuse(_cfg: CloudConfig) -> None:
        raise PermissionError("AccessDenied")

    monkeypatch.setattr(cloud_offload, "probe_bucket", refuse)
    body = http.post("/api/v1/offload/credentials/test").json()
    assert body["ok"] is False and body["bucket"] == "b3" and "PermissionError" in body["error"]
    monkeypatch.setattr(cloud_offload, "probe_bucket", lambda _cfg: None)
    assert http.post("/api/v1/offload/credentials/test").json() == {
        "ok": True,
        "bucket": "b3",
        "error": None,
        "missing": [],
    }


def test_keychain_write_keeps_the_secret_off_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] the secret is written to the Keychain [then] it goes on stdin to security -i, never argv, [else stop]."""
    calls: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append({"argv": argv, "input": kwargs.get("input")})
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(credentials, "keychain_available", lambda: True)
    monkeypatch.setattr(credentials, "keychain_read", lambda _name: 'a"b\\c')
    monkeypatch.setattr(credentials.subprocess, "run", fake_run)
    credentials.keychain_write("R2_SECRET_ACCESS_KEY", 'a"b\\c')
    assert calls[0]["argv"] == ["/usr/bin/security", "-i"]
    assert '-w "a\\"b\\\\c"' in calls[0]["input"]
    with pytest.raises(credentials.CredentialsError):
        credentials.keychain_write("R2_SECRET_ACCESS_KEY", "two\nlines")


def test_cli_configure_reads_secret_from_stdin() -> None:
    """[if] configure runs with --secret-stdin [then] the secret comes from stdin into the PUT body, [else stop]."""
    parse = cloud_cli._parser().parse_args
    args = parse(["configure", "--account-id", "A", "--key-id", "K", "--bucket", "B", "--secret-stdin"])
    method, path, body = cloud_cli.request_for(args, io.StringIO(SECRET + "\n"))
    assert (method, path) == ("PUT", "/api/v1/offload/credentials")
    assert body == {"account_id": "A", "access_key_id": "K", "bucket": "B", "secret_access_key": SECRET}
    assert cloud_cli.request_for(parse(["test"]), io.StringIO("")) == ("POST", "/api/v1/offload/credentials/test", None)
    with pytest.raises(ValueError):
        cloud_cli.request_for(parse(["configure"]), io.StringIO(""))


@pytest.mark.requirement("OFFLOAD-16579")
def test_test_route_lists_missing_fields_and_keeps_the_cli_text(http: TestClient, store: dict[str, str]) -> None:
    """[if] a field is missing [then] the test route lists it in ``missing`` and keeps the CLI error text, [else stop]."""
    credentials.update(account_id="a", access_key_id="k", bucket="b3")
    body = http.post("/api/v1/offload/credentials/test").json()
    assert body["ok"] is False
    assert body["missing"] == ["R2_SECRET_ACCESS_KEY"]
    assert body["error"].startswith("OFFLOAD_CREDENTIALS_MISSING: ") and "R2_SECRET_ACCESS_KEY" in body["error"]
