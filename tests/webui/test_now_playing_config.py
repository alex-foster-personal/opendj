"""NOWP-16433: GET/PUT /api/v1/now-playing/config (issue #15401).

[if] PUT changes a field it was not sent, returns the password, or accepts a bad value [then] fail, [else stop].
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.now_playing import config as streaming_config
from apps.webui.server.routes import now_playing

pytestmark = pytest.mark.requirement("NOWP-16433")

_URL = "/api/v1/now-playing/config"
_EMPTY = {"file_path": None, "obs_url": None, "obs_input_name": None, "password_set": False}


def _client(root: Path) -> TestClient:
    app = FastAPI()
    app.include_router(now_playing.router, prefix="/api/v1")
    app.state.sets_root = root
    return TestClient(app)


def test_get_without_file_answers_defaults(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        res = c.get(_URL)
    assert res.status_code == 200, "if GET with no file is not 200 then broken"
    assert res.json() == _EMPTY, "if GET with no file answers anything but defaults then broken"


def test_put_applies_only_the_fields_sent(tmp_path: Path) -> None:
    text_file = tmp_path / "now-playing.txt"
    with _client(tmp_path) as c:
        assert c.put(_URL, json={"file_path": str(text_file)}).status_code == 200
        res = c.put(_URL, json={"obs_url": "ws://127.0.0.1:4455", "obs_input_name": "Now Playing"})
        body = c.get(_URL).json()
    assert res.status_code == 200
    assert body == {
        "file_path": str(text_file),
        "obs_url": "ws://127.0.0.1:4455",
        "obs_input_name": "Now Playing",
        "password_set": False,
    }, "if PUT {obs_url, obs_input_name} does not apply them or changes file_path then broken"


def test_password_is_write_only_and_null_clears_it(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        res = c.put(_URL, json={"password": "s3cret"})
        assert res.status_code == 200
        assert "s3cret" not in res.text, "if a PUT body echoes the password then broken"
        assert res.json()["password_set"] is True, "if password_set is not true after a password PUT then broken"
        got = c.get(_URL)
        assert "s3cret" not in got.text, "if GET returns the password then broken"
        cleared = c.put(_URL, json={"password": None}).json()
    assert cleared["password_set"] is False, "if PUT {password: null} leaves password_set true then broken"


def test_bad_obs_url_is_422_naming_the_field(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        res = c.put(_URL, json={"obs_url": "http://x"})
    assert res.status_code == 422, "if obs_url http://x is not a 422 then broken"
    assert "obs_url" in res.json()["detail"], "if the 422 does not name obs_url then broken"


def test_file_path_with_missing_parent_is_422_and_not_created(tmp_path: Path) -> None:
    missing = tmp_path / "nope" / "now-playing.txt"
    with _client(tmp_path) as c:
        res = c.put(_URL, json={"file_path": str(missing)})
    assert res.status_code == 422, "if a file_path with a missing parent is accepted then broken"
    assert not missing.parent.exists(), "if the missing parent folder is created then broken"


def test_unknown_field_is_refused(tmp_path: Path) -> None:
    with _client(tmp_path) as c:
        res = c.put(_URL, json={"obs_password": "x"})
    assert res.status_code == 422, "if an unknown body key is accepted then broken"


def test_save_goes_through_os_replace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str]] = []
    real_replace = os.replace

    def spy(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(streaming_config.os, "replace", spy)
    with _client(tmp_path) as c:
        assert c.put(_URL, json={"obs_input_name": "NP"}).status_code == 200
    assert calls and calls[0][1] == str(tmp_path / streaming_config.CONFIG_FILENAME), (
        "if the config is not written through os.replace then broken"
    )
    assert json.loads((tmp_path / streaming_config.CONFIG_FILENAME).read_text())["obs_input_name"] == "NP"


def test_malformed_file_is_not_read_as_defaults(tmp_path: Path) -> None:
    (tmp_path / streaming_config.CONFIG_FILENAME).write_text("{not json", encoding="utf-8")
    with _client(tmp_path) as c:
        res = c.get(_URL)
    assert res.status_code == 500, "if a malformed now-playing.json is silently read as defaults then broken"
    assert streaming_config.CONFIG_FILENAME in res.json()["detail"]
