"""Installed REC dispatch uses the shared HTTP recovery operation.

[if] opendj rec recover runs [then] it preserves recovery guards and errors, [else stop].
"""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from apps.opendj_cli import rec_cli
from apps.opendj_cli.__main__ import main
from apps.opendj_cli.api_cli import _BackendTarget
from apps.sets import rec_cli as sets_rec_cli

pytestmark = pytest.mark.requirement("SET-12844")


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.parametrize("state", ["stale", "live", "idle", "changed"])
def test_recovery_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    as_json: bool,
    state: str,
) -> None:
    lock = tmp_path / "engine.lock"
    calls: list[str] = []

    def resolve(*, lock_path: Path | None) -> _BackendTarget:
        assert lock_path == lock
        return _BackendTarget("http://recorder")

    def call(base_url: str, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        assert base_url == "http://recorder"
        calls.append(method)
        if method == "GET":
            return {"active": state != "idle", "recoverable": state != "live", "session_id": "set", "pid": 123}
        assert path == "/api/sets/recorder/set/recover"
        assert body == {"expected_pid": 123}
        if state == "changed":
            raise sets_rec_cli.RecCommandFailed('409 {"detail":"recorder ownership changed"}')
        return {"active": False, "session_id": None}

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", resolve)
    monkeypatch.setattr(sets_rec_cli, "_call", call)
    argv = ["--lock", str(lock), "rec", "recover"]
    code = main(["--json", *argv] if as_json else argv)
    output = capsys.readouterr()
    assert code == (0 if state == "stale" else 1)
    assert calls == (["GET", "POST"] if state in ("stale", "changed") else ["GET"])
    if state == "stale":
        assert json.loads(output.out) == {"active": False, "session_id": None}
    else:
        message = json.loads(output.out)["error"]["message"] if as_json else output.err
        if state == "live":
            assert "123" in message and "set" in message
        elif state == "idle":
            assert "nothing to recover" in message
        elif state == "changed":
            assert '409 {"detail":"recorder ownership changed"}' in message


@pytest.mark.parametrize("rest", [[], ["recover", "extra"]])
def test_bad_usage_never_resolves_backend(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], rest: list[str]
) -> None:
    def resolve(**kwargs: Any) -> _BackendTarget:
        raise AssertionError("bad usage attempted backend discovery")

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", resolve)
    assert main(["--json", "rec", *rest]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "usage"


def test_missing_engine(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--json", "--lock", str(tmp_path / "missing.lock"), "rec", "recover"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "engine_not_running"


def test_help_needs_no_engine(capsys: pytest.CaptureFixture[str]) -> None:
    assert rec_cli.run(["--help"]) == 0
    assert "opendj rec recover" in capsys.readouterr().out


_DAEMON_ROWS = [
    {
        "session_id": "set-new",
        "started_at": "2026-11-16T21:00:00Z",
        "ended_at": "2026-11-16T22:00:00Z",
        "share_state": "local",
    },
    {
        "session_id": "set-old",
        "started_at": "2026-11-15T21:00:00Z",
        "ended_at": "2026-11-15T22:00:00Z",
        "share_state": "shared_cloud",
    },
]


def _list_daemon(monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], seen: list[str]) -> None:
    def call(base_url: str, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        seen.append(f"{method} {base_url}{path}")
        return rows

    def no_disk_walk(**kwargs: Any) -> Any:
        raise AssertionError("rec list read a local sets folder")

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", lambda **kwargs: _BackendTarget("http://recorder"))
    monkeypatch.setattr(sets_rec_cli, "_call", call)
    monkeypatch.setattr("apps.sets.sessions.list_sessions", no_disk_walk)


@pytest.mark.requirement("SET-15457")
def test_rec_list_prints_the_daemon_sessions_newest_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon lists two finalized sessions [then] rec list prints both in its newest-first order, [else stop]."""
    seen: list[str] = []
    _list_daemon(monkeypatch, _DAEMON_ROWS, seen)
    assert main(["rec", "list"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert seen == ["GET http://recorder/api/sets"]
    assert [line.split("\t") for line in lines] == [
        ["set-new", "2026-11-16T21:00:00Z", "2026-11-16T22:00:00Z", "local"],
        ["set-old", "2026-11-15T21:00:00Z", "2026-11-15T22:00:00Z", "shared_cloud"],
    ]
    assert main(["--json", "rec", "list"]) == 0
    assert json.loads(capsys.readouterr().out) == _DAEMON_ROWS


@pytest.mark.requirement("SET-15457")
def test_rec_list_with_no_sessions_says_so_and_succeeds(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon has zero sessions [then] rec list prints no sessions recorded yet and exits 0, [else stop]."""
    _list_daemon(monkeypatch, [], [])
    assert main(["rec", "list"]) == 0
    assert capsys.readouterr().out == "no sessions recorded yet\n"


@pytest.mark.requirement("SET-15457")
def test_rec_list_unreachable_daemon_fails_naming_the_origin(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon is unreachable [then] rec list exits failed naming the origin, never a local folder, [else stop]."""
    origin = "http://127.0.0.1:9"

    def no_disk_walk(**kwargs: Any) -> Any:
        raise AssertionError("rec list fell back to a local sets folder")

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", lambda **kwargs: _BackendTarget(origin))
    monkeypatch.setattr("apps.sets.sessions.list_sessions", no_disk_walk)
    assert main(["--json", "rec", "list"]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "rec_failed" and origin in error["message"]


class _Answer:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._payload


def _daemon(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[str]:
    """Point ``opendj rec`` at a fake daemon; any subprocess is a test failure."""
    urls: list[str] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _Answer:
        urls.append(request.full_url)
        return answer(request)

    def no_subprocess(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("rec devices listed inputs itself instead of asking the daemon")

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", lambda *, lock_path: _BackendTarget("http://daemon"))
    monkeypatch.setattr(sets_rec_cli.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(subprocess, "run", no_subprocess)
    monkeypatch.setattr(subprocess, "Popen", no_subprocess)
    return urls


@pytest.mark.requirement("SET-15478")
def test_rec_devices_prints_the_daemon_inputs_in_host_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon lists two named inputs [then] rec devices prints both in host order, [else stop]."""
    listing = {
        "devices": [
            {"index": 0, "name": "MacBook Pro Microphone", "loopback": False},
            {"index": 1, "name": "BlackHole 2ch", "loopback": True},
        ],
        "default_name": "BlackHole 2ch",
    }
    urls = _daemon(monkeypatch, lambda request: _Answer(json.dumps(listing).encode()))
    assert main(["rec", "devices"]) == 0
    out = capsys.readouterr().out
    assert urls == ["http://daemon/api/sets/recorder/devices"]
    assert json.loads(out) == listing
    assert [device["name"] for device in json.loads(out)["devices"]] == ["MacBook Pro Microphone", "BlackHole 2ch"]


@pytest.mark.requirement("SET-15478")
def test_rec_devices_prints_the_refusal_when_no_capture_engine(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] the daemon cannot list capture inputs [then] rec devices exits 0 with its refusal body, [else stop]."""
    refusal = {"detail": "UNKNOWN: ffmpeg not found; cannot list capture inputs"}

    def answer(request: urllib.request.Request) -> _Answer:
        body = io.BytesIO(json.dumps(refusal).encode())
        raise urllib.error.HTTPError(request.full_url, 503, "Service Unavailable", Message(), body)

    _daemon(monkeypatch, answer)
    assert main(["rec", "devices"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == refusal
    assert "devices" not in printed


@pytest.mark.parametrize("as_json", [False, True])
@pytest.mark.requirement("SET-15478")
def test_rec_devices_fails_naming_an_unreachable_daemon(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], as_json: bool
) -> None:
    """[if] the daemon is down [then] rec devices exits failed naming it unreachable, [else stop]."""

    def answer(request: urllib.request.Request) -> _Answer:
        raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))

    _daemon(monkeypatch, answer)
    code = main(["--json", "rec", "devices"] if as_json else ["rec", "devices"])
    output = capsys.readouterr()
    assert code == 1
    message = json.loads(output.out)["error"]["message"] if as_json else output.err
    assert "unreachable" in message
    assert '"devices"' not in output.out


def _timeline_call(
    monkeypatch: pytest.MonkeyPatch, calls: list[str], *, body: bytes | None = None, error: str | None = None
) -> None:
    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", lambda *, lock_path: _BackendTarget("http://recorder"))

    def call(base_url: str, method: str, path: str, body_: Any = None, *, parse_json: bool = True) -> bytes:
        calls.append(f"{method} {path} parse_json={parse_json}")
        if error is not None:
            raise sets_rec_cli.RecCommandFailed(error)
        assert body is not None
        return body

    monkeypatch.setattr(sets_rec_cli, "_call", call)


@pytest.mark.requirement("SET-15456")
def test_timeline_prints_one_event_per_line_in_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] session S has three timeline events [then] rec timeline S prints three JSON lines in order, [else stop]."""
    events = [
        {"t": 0.0, "deck": 1, "kind": "load"},
        {"t": 1.5, "deck": 2, "kind": "play"},
        {"t": 3.0, "deck": 1, "kind": "cue"},
    ]
    calls: list[str] = []
    _timeline_call(monkeypatch, calls, body=b"".join(json.dumps(e).encode() + b"\n" for e in events))
    assert main(["rec", "timeline", "S"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line) for line in lines] == events
    assert calls == ["GET /api/sets/S/timeline parse_json=False"]


@pytest.mark.requirement("SET-15456")
def test_timeline_missing_session_fails_with_404_body(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] session S is missing [then] rec timeline S exits failed with the 404 body and no stdout, [else stop]."""
    _timeline_call(monkeypatch, [], error='GET /api/sets/S/timeline: 404 {"detail":"session not found"}')
    assert main(["rec", "timeline", "S"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert '404 {"detail":"session not found"}' in output.err


@pytest.mark.requirement("SET-15456")
def test_timeline_empty_session_prints_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] session S has an empty timeline [then] rec timeline S prints nothing and exits 0, [else stop]."""
    _timeline_call(monkeypatch, [], body=b"")
    assert main(["rec", "timeline", "S"]) == 0
    output = capsys.readouterr()
    assert output.out == "" and output.err == ""


SHARE = {
    "session_id": "S",
    "share_state": "shared_cloud",
    "share_url": "https://share.example/s/S",
    "content": {"title": "Friday set", "tracks": [{"artist": "A", "title": "T"}]},
}


def _share_daemon(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[tuple[str, str, Any]]:
    """Point ``opendj rec share`` at a fake daemon and record each request's method, URL and body."""
    requests: list[tuple[str, str, Any]] = []

    def urlopen(request: urllib.request.Request, timeout: float) -> _Answer:
        body = json.loads(request.data) if request.data else None
        requests.append((request.get_method(), request.full_url, body))
        return answer(request)

    monkeypatch.setattr(rec_cli, "resolve_backend_base_url", lambda *, lock_path: _BackendTarget("http://daemon"))
    monkeypatch.setattr(sets_rec_cli.urllib.request, "urlopen", urlopen)
    return requests


@pytest.mark.requirement("SET-15838")
def test_rec_share_get_prints_the_metadata_only_share(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] session S is published [then] rec share get S prints its metadata-only share JSON, [else stop]."""
    requests = _share_daemon(monkeypatch, lambda request: _Answer(json.dumps(SHARE).encode()))
    assert main(["rec", "share", "get", "S"]) == 0
    out = capsys.readouterr().out
    assert requests == [("GET", "http://daemon/api/sets/S/share", None)]
    assert json.loads(out) == SHARE
    assert "audio" not in out and ".mp3" not in out


@pytest.mark.requirement("SET-15838")
def test_rec_share_publish_returns_the_https_share_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """[if] session S is finalized and private [then] rec share publish S prints an https share_url, [else stop]."""
    requests = _share_daemon(monkeypatch, lambda request: _Answer(json.dumps(SHARE).encode()))
    assert main(["rec", "share", "publish", "S"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert requests == [("POST", "http://daemon/api/sets/S/share", {"confirm_metadata_only": True})]
    assert printed["share_url"].startswith("https://")


@pytest.mark.parametrize("verb", ["get", "publish"])
@pytest.mark.requirement("SET-15838")
def test_rec_share_missing_session_fails_with_404_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path, verb: str
) -> None:
    """[if] session S does not exist [then] rec share S exits failed with the 404 and creates no directory, [else stop]."""

    def answer(request: urllib.request.Request) -> _Answer:
        body = io.BytesIO(b'{"detail":"session not found"}')
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", Message(), body)

    monkeypatch.chdir(tmp_path)
    requests = _share_daemon(monkeypatch, answer)
    assert main(["rec", "share", verb, "S"]) == 1
    output = capsys.readouterr()
    assert [url for _, url, _ in requests] == ["http://daemon/api/sets/S/share"]
    assert output.out == ""
    assert '404 {"detail":"session not found"}' in output.err
    assert list(tmp_path.iterdir()) == []
