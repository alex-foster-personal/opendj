"""STREAM-16137: Icecast source client PUT, SOURCE fallback and auth (issue #15199).

[if] a source connects [then] headers and bytes match its config, [else stop].
[if] PUT returns 405 [then] SOURCE retries once with fallback counted, [else stop].
[if] auth fails [then] retry waits for config change and secrets stay hidden, [else stop].
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from typing import Any

import pytest

from apps.stream.icecast import (
    IcecastClient,
    ProtocolError,
    build_source_request,
    parse_status_code,
)
from apps.stream.icecast_config import (
    PASSWORD_PLACEHOLDER,
    IcecastConfigRefused,
    parse_icecast_config,
)
from apps.stream.icecast_meta import metadata_request_path
from tests.stream.fake_icecast import FakeIcecast, Mode

pytestmark = [pytest.mark.requirement("STREAM-16137")]

PASSWORD = "s3cret-pw"


def _raw_config(port: int, **over: Any) -> dict[str, Any]:
    return {
        "host": "127.0.0.1",
        "port": port,
        "mount": "/live",
        "user": "source",
        "password": PASSWORD,
        "format": "mp3",
        "bitrate": 192,
        "name": "Open DJ Live",
        "description": "Friday set",
        "genre": "House",
        "public": True,
    } | over


def _config(port: int, **over: Any) -> Any:
    return parse_icecast_config(_raw_config(port, **over))


def _encoder_chunks(count: int, size: int = 4096, seed: int = 7) -> list[bytes]:
    return [bytes((i * seed + j) % 256 for j in range(size)) for i in range(count)]


class _Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, delay: float) -> None:
        self.calls.append(delay)


@pytest.fixture
def run() -> Iterator[Callable[..., tuple[FakeIcecast, IcecastClient]]]:
    started: list[tuple[FakeIcecast, IcecastClient]] = []

    def _start(mode: Mode = "put", *, sleep: _Sleeps | None = None, auth_ok: bool = True, **over: Any):
        fake = FakeIcecast(mode, password=PASSWORD, auth_ok=auth_ok).__enter__()
        client = IcecastClient(_config(fake.port, **over), sleep=sleep or _Sleeps())
        started.append((fake, client))
        client.start()
        return fake, client

    yield _start
    for fake, client in started:
        client.stop()
        fake.__exit__(None, None, None)


def _wait_connected(fake: FakeIcecast, client: IcecastClient) -> None:
    fake.wait_for(lambda: client.status().connected)


def test_put_request_headers_and_body_match_config(run) -> None:
    fake, client = run("put")
    _wait_connected(fake, client)
    chunks = _encoder_chunks(10)
    for chunk in chunks:
        client.feed(chunk)
    total = sum(map(len, chunks))
    fake.wait_for(lambda: client.status().bytes_sent == total)
    req = fake.source_requests()[0]
    fake.wait_for(lambda: len(req.body) == total)
    assert (req.verb, req.path, req.version) == ("PUT", "/live", "HTTP/1.1")
    assert req.headers["authorization"] == "Basic " + base64.b64encode(f"source:{PASSWORD}".encode()).decode()
    assert req.headers["content-type"] == "audio/mpeg"
    assert req.headers["ice-name"] == "Open DJ Live"
    assert req.headers["ice-description"] == "Friday set"
    assert req.headers["ice-genre"] == "House"
    assert req.headers["ice-public"] == "1"
    assert req.headers["ice-bitrate"] == "192"
    assert req.headers["ice-audio-info"] == "bitrate=192"
    assert bytes(req.body) == b"".join(chunks)
    assert client.status().protocol == "put"
    assert client.status().fallbacks == 0


def test_source_fallback_on_405(run) -> None:
    fake, client = run("source_only")
    _wait_connected(fake, client)
    chunk = _encoder_chunks(1)[0]
    client.feed(chunk)
    reqs = fake.source_requests()
    assert [r.verb for r in reqs] == ["PUT", "SOURCE"]
    assert reqs[1].path == "/live"
    assert reqs[1].version == "HTTP/1.0"
    assert "expect" not in reqs[1].headers
    fake.wait_for(lambda: bytes(reqs[1].body) == chunk)
    status = client.status()
    assert status.fallbacks == 1
    assert status.protocol == "source"


def test_fallback_when_closed_before_continue(run) -> None:
    fake, client = run("put_close")
    _wait_connected(fake, client)
    assert [r.verb for r in fake.source_requests()] == ["PUT", "SOURCE"]
    assert client.status().fallbacks == 1


def test_auth_failed_not_retried_until_config_changes(run) -> None:
    sleeps = _Sleeps()
    fake, client = run("put", sleep=sleeps, password="wrong-pw")
    fake.wait_for(lambda: client.status().state == "auth_failed")
    fake.wait_for(lambda: True, timeout=0.3)
    assert len(fake.source_requests()) == 1
    assert sleeps.calls == []
    assert client.status().last_error == "auth_failed"
    client.update_config(_config(fake.port))
    _wait_connected(fake, client)
    assert len(fake.source_requests()) == 2


def test_password_never_leaks(run, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake, client = run("put", auth_ok=False)
    fake.wait_for(lambda: client.status().state == "auth_failed")
    fake.auth_ok = True
    client.update_config(_config(fake.port, genre="Techno"))
    _wait_connected(fake, client)
    fake.drop_active()
    fake.wait_for(lambda: client.status().reconnects >= 1 and client.status().connected)
    b64 = base64.b64encode(f"source:{PASSWORD}".encode()).decode()
    dumped = json.dumps(client.status().to_dict())
    for secret in (PASSWORD, b64):
        assert secret not in caplog.text
        assert secret not in dumped
        assert secret not in repr(_config(fake.port))
    assert client.status().config["password"] == PASSWORD_PLACEHOLDER


def test_source_request_has_no_expect_and_status_accepts_icy() -> None:
    cfg = _config(8000, public=False)
    source = build_source_request(cfg, "SOURCE").decode()
    assert source.startswith("SOURCE /live HTTP/1.0\r\n")
    assert "Expect" not in source
    assert "ice-public: 0\r\n" in source
    assert "Expect: 100-continue" in build_source_request(cfg, "PUT").decode()
    assert parse_status_code(b"ICY 200 OK") == 200
    assert parse_status_code(b"HTTP/1.1 100 Continue") == 100
    with pytest.raises(ProtocolError):
        parse_status_code(b"garbage")
    assert metadata_request_path("/live", "A - B").startswith(
        "/admin/metadata?mount=%2Flive&mode=updinfo&song=A%20-%20B"
    )


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda r: r.pop("genre"), "missing key: genre"),
        (lambda r: r.update(extra=1), "unknown key: extra"),
        (lambda r: r.update(mount="live"), "mount"),
        (lambda r: r.update(mount="/a b"), "mount"),
        (lambda r: r.update(name="x\r\nX-Evil: 1"), "name must not contain CR or LF"),
        (lambda r: r.update(port=0), "port"),
        (lambda r: r.update(format="flac"), "format"),
        (lambda r: r.update(public="yes"), "public"),
    ],
)
def test_parse_config_rejects(mutate: Callable[[dict[str, Any]], Any], needle: str) -> None:
    raw = _raw_config(8000)
    mutate(raw)
    with pytest.raises(IcecastConfigRefused, match=needle):
        parse_icecast_config(raw)


def test_config_redaction() -> None:
    cfg = _config(8000)
    assert cfg.public_dict()["password"] == PASSWORD_PLACEHOLDER
    assert replace(cfg, password="").public_dict()["password"] == ""
    assert PASSWORD not in repr(cfg)


def test_opus_uses_ogg_content_type_and_in_band_metadata() -> None:
    cfg = _config(8000, format="opus")
    assert cfg.content_type == "audio/ogg"
    assert cfg.has_inband_metadata
