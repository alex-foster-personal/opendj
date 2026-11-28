"""STREAM-16137: Icecast updinfo metadata and reconnect backoff (issue #15200).

[if] now-playing changes [then] send one updinfo with hidden masking, [else stop].
[if] the stream is Ogg [then] metadata is in-band without admin requests, [else stop].
[if] a socket drops [then] retry at 2 s then 4 s and discard gap bytes, [else stop].
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from apps.stream import icecast
from apps.stream.icecast import IcecastClient
from apps.stream.icecast_backoff import BoundedByteQueue, next_backoff
from apps.stream.icecast_config import parse_icecast_config
from apps.stream.icecast_meta import metadata_mode_for_format, song_text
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
    def __init__(self, during: Callable[[], None] | None = None) -> None:
        self.calls: list[float] = []
        self.during = during

    def __call__(self, delay: float) -> None:
        self.calls.append(delay)
        if self.during is not None:
            self.during()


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


def test_now_playing_sends_one_updinfo(run) -> None:
    fake, client = run("put")
    _wait_connected(fake, client)
    client.on_now_playing(1, "Artist", "Title & Co", hidden=False)
    client.on_now_playing(1, "Artist", "Title & Co", hidden=False)
    fake.wait_for(lambda: client.status().metadata_updates == 1)
    client.feed(b"x")
    fake.wait_for(lambda: client.status().bytes_sent == 1)
    assert fake.metadata_queries == [{"mount": "/live", "mode": "updinfo", "song": "Artist - Title & Co"}]
    assert "song=Artist%20-%20Title%20%26%20Co" in fake.metadata_raw[0]
    assert client.status().last_song == "Artist - Title & Co"


def test_hidden_track_sends_id_dash_id(run) -> None:
    fake, client = run("put")
    _wait_connected(fake, client)
    client.on_now_playing(4, "Secret", "Dubplate", hidden=True)
    fake.wait_for(lambda: client.status().metadata_updates == 1)
    assert fake.metadata_queries[0]["song"] == "ID - ID"
    assert song_text("Secret", "Dubplate", hidden=True) == "ID - ID"


def test_ogg_sends_no_metadata(run) -> None:
    fake, client = run("put", format="ogg")
    _wait_connected(fake, client)
    client.on_now_playing(1, "Artist", "Title", hidden=False)
    client.feed(b"o")
    fake.wait_for(lambda: client.status().bytes_sent == 1)
    assert fake.metadata_queries == []
    status = client.status()
    assert status.metadata_mode == "in_band"
    assert status.metadata_updates == 0
    assert metadata_mode_for_format("ogg") == "in_band"
    assert fake.source_requests()[0].headers["content-type"] == "audio/ogg"


def test_reconnect_backoff_2_then_4_and_gap_bytes_dropped(run) -> None:
    gap = b"G" * 1000
    holder: dict[str, IcecastClient] = {}
    sleeps = _Sleeps(during=lambda: holder["client"].feed(gap))
    fake, client = run("put", sleep=sleeps)
    holder["client"] = client
    _wait_connected(fake, client)
    first = _encoder_chunks(2, seed=3)
    for chunk in first:
        client.feed(chunk)
    fake.wait_for(lambda: client.status().bytes_sent == sum(map(len, first)))
    fake.refuse_next(1)
    fake.drop_active()
    fake.wait_for(lambda: client.status().reconnects == 2 and client.status().connected)
    after = _encoder_chunks(1, seed=11)[0]
    client.feed(after)
    reqs = fake.source_requests()
    fake.wait_for(lambda: bytes(reqs[-1].body) == after)
    assert sleeps.calls == [2.0, 4.0]
    status = client.status()
    assert status.reconnects == 2
    assert status.bytes_dropped >= 2 * len(gap)
    assert status.queued_bytes <= icecast.MAX_QUEUED_BYTES
    assert all(gap not in bytes(r.body) for r in reqs)
    assert status.last_error is None


def test_backoff_caps_at_30() -> None:
    seq, prev = [], None
    for _ in range(7):
        prev = next_backoff(prev)
        seq.append(prev)
    assert seq == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]


def test_chunk_queue_is_bounded() -> None:
    queue = BoundedByteQueue(max_bytes=10)
    dropped = sum(queue.put(b"abcd") for _ in range(5))
    assert queue.size <= 10
    assert dropped == 12
    assert queue.clear() == 8
