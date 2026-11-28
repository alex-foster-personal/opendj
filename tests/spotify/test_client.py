"""Tests for apps.spotify.client -- fetch + cache + pagination + retry."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from apps.spotify.client import (
    CONNECT_WEB_PLAYBACK_SCOPES,
    DEFAULT_REDIRECT_URI,
    DEFAULT_SCOPES,
    MissingCredentialsError,
    SpotifyClient,
)

from .fake_spotipy import FakeSpotipy, make_meta, make_track


def _fake_spotipy_client(**kwargs: object) -> SimpleNamespace:
    return SimpleNamespace(**kwargs)


@pytest.fixture
def fake_cache_dir(tmp_path: Path) -> Path:
    d = tmp_path / "cache"
    d.mkdir()
    return d


@pytest.mark.requirement("SPOTIFY-11967")
def test_default_scopes_stay_on_playlist_and_history_only() -> None:
    """[if] DEFAULT_SCOPES is read [then] it lists import and history scopes only, [else stop]."""
    assert DEFAULT_SCOPES == "playlist-read-private playlist-read-collaborative user-read-recently-played"


@pytest.mark.requirement("SPOTIFY-11967")
def test_connect_playback_scopes_are_not_in_default_login_scopes() -> None:
    """[if] CONNECT_WEB_PLAYBACK_SCOPES is read [then] login DEFAULT_SCOPES excludes each one, [else stop]."""
    default = set(DEFAULT_SCOPES.split())
    for scope in CONNECT_WEB_PLAYBACK_SCOPES.split():
        assert scope not in default


def test_from_env_uses_registered_loopback_callback(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    captured: dict[str, object] = {}

    def fake_pkce(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "configured-client-id")
    monkeypatch.setitem(
        sys.modules,
        "spotipy",
        SimpleNamespace(Spotify=_fake_spotipy_client),
    )
    monkeypatch.setitem(
        sys.modules,
        "spotipy.oauth2",
        SimpleNamespace(SpotifyPKCE=fake_pkce),
    )

    SpotifyClient.from_env(cache_dir=tmp_path)

    assert DEFAULT_REDIRECT_URI == "http://127.0.0.1:8888/callback"
    assert captured["redirect_uri"] == DEFAULT_REDIRECT_URI


@pytest.mark.requirement("CAT-01")
def test_from_env_raises_when_client_id_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
    with pytest.raises(MissingCredentialsError):
        SpotifyClient.from_env()


@pytest.mark.requirement("SPOT-9013")
def test_from_saved_reads_saved_client_id_and_requires_token(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """[if] SPOTIFY_CLIENT_ID is unset [then] from_saved uses the saved file, [else stop]."""
    from apps.spotify.client import ReauthorizationRequired

    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)
    client_id_path = tmp_path / "spotify-client.json"
    client_id_path.write_text(
        json.dumps({"client_id": "a" * 32}),
        encoding="utf-8",
    )
    token_path = tmp_path / "token.json"

    captured: dict[str, object] = {}

    def fake_pkce(**kwargs: object) -> object:
        captured.update(kwargs)
        auth = MagicMock()
        auth.get_cached_token.return_value = None
        return auth

    monkeypatch.setitem(
        sys.modules,
        "spotipy",
        SimpleNamespace(Spotify=_fake_spotipy_client),
    )
    monkeypatch.setitem(
        sys.modules,
        "spotipy.oauth2",
        SimpleNamespace(SpotifyPKCE=fake_pkce),
    )

    with pytest.raises(ReauthorizationRequired):
        SpotifyClient.from_saved(
            interactive=False,
            client_id_path=client_id_path,
            token_path=token_path,
        )
    assert captured.get("client_id") == "a" * 32
    assert captured.get("open_browser") is False


@pytest.mark.requirement("CAT-01")
def test_fetch_single_page(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(
        meta=make_meta(),
        items_pages=[[make_track(spotify_id="trk1"), make_track(spotify_id="trk2")]],
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)

    assert playlist.id == "37i9dQZF1DXcBWIGoYBM5M"
    assert playlist.track_count == 2
    assert playlist.tracks[0].spotify_id == "trk1"
    assert playlist.tracks[0].isrc == "USABC2500001"


@pytest.mark.requirement("CAT-01")
def test_fetch_paginates_over_multiple_pages(fake_cache_dir: Path) -> None:
    page1 = [make_track(spotify_id=f"t{i:03d}") for i in range(100)]
    page2 = [make_track(spotify_id=f"t{i:03d}") for i in range(100, 200)]
    page3 = [make_track(spotify_id=f"t{i:03d}") for i in range(200, 250)]
    fake = FakeSpotipy(meta=make_meta(), items_pages=[page1, page2, page3])

    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)

    assert playlist.track_count == 250
    kinds = [op for op, _ in fake.call_log]
    assert kinds == ["playlist", "playlist_items", "playlist_items", "playlist_items"]


@pytest.mark.requirement("CAT-01")
def test_fetch_writes_cache_and_reuses_it(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(
        meta=make_meta(),
        items_pages=[[make_track(spotify_id="t1")]],
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=True)
    assert len(fake.call_log) == 2
    client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=True)
    assert len(fake.call_log) == 2  # served from cache
    client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)
    assert len(fake.call_log) == 4


@pytest.mark.requirement("CAT-01")
def test_fetch_handles_null_track_entry(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(
        meta=make_meta(),
        items_pages=[[{"track": None}, make_track(spotify_id="t1")]],
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)
    assert playlist.track_count == 1


@pytest.mark.requirement("CAT-01")
def test_fetch_local_track_has_no_isrc(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(
        meta=make_meta(),
        items_pages=[[make_track(spotify_id=None, isrc=None, is_local=True)]],
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)
    t = playlist.tracks[0]
    assert t.is_local is True
    assert t.isrc is None


@pytest.mark.requirement("CAT-01")
def test_fetch_retries_once_on_401(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(
        meta=make_meta(),
        items_pages=[[make_track(spotify_id="t1")]],
        raise_401_once_on="playlist",
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)
    assert playlist.track_count == 1
    kinds = [op for op, _ in fake.call_log]
    assert kinds.count("playlist") == 2


@pytest.mark.requirement("CAT-01")
def test_cache_write_uses_utf8_encoding(fake_cache_dir: Path) -> None:
    """Regression: _write_cache must pass encoding=utf-8 so non-ASCII
    track names survive on non-UTF-8 locales (e.g. Windows cp1252).
    """
    fake = FakeSpotipy(
        meta=make_meta(name="Café del Mar"),
        items_pages=[[make_track(spotify_id="t1", name="Nuit d'été")]],
    )
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    playlist = client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=False)
    assert playlist.name == "Café del Mar"
    cache_file = fake_cache_dir / "37i9dQZF1DXcBWIGoYBM5M.json"
    raw = cache_file.read_text(encoding="utf-8")
    assert "Café del Mar" in raw
    assert "Nuit d'été" in raw


@pytest.mark.requirement("CAT-01")
def test_cache_freshness_honours_ttl(fake_cache_dir: Path) -> None:
    fake = FakeSpotipy(meta=make_meta(), items_pages=[[make_track(spotify_id="t1")]])
    client = SpotifyClient(fake, cache_dir=fake_cache_dir, cache_ttl=1)
    client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=True)
    cache_file = fake_cache_dir / "37i9dQZF1DXcBWIGoYBM5M.json"
    past = time.time() - 7200
    os.utime(cache_file, (past, past))
    before = len(fake.call_log)
    client.fetch_playlist("37i9dQZF1DXcBWIGoYBM5M", use_cache=True)
    assert len(fake.call_log) > before


@pytest.mark.requirement("CAT-01")
def test_fetch_playlist_rejects_traversal_id(fake_cache_dir: Path) -> None:
    """Regression for SECURITY-RED-TEAM finding 2 (MEDIUM).

    A malicious playlist_id must never produce a cache path outside
    the sandboxed cache dir. The fetch must raise ValueError before
    any filesystem write happens.
    """
    fake = FakeSpotipy(meta=make_meta(), items_pages=[[make_track(spotify_id="t1")]])
    client = SpotifyClient(fake, cache_dir=fake_cache_dir)
    bad_ids = [
        "../../evil",
        "../../etc/passwd",
        "/absolute/path",
        "not\\windows",
        "has space",
        "has.dot",
        "-leadingdash",
        "has_underscore",
        "",
    ]
    for bad in bad_ids:
        with pytest.raises(ValueError):
            client.fetch_playlist(bad, use_cache=False)
    # And the sandbox dir contains no leaked files.
    assert list(fake_cache_dir.iterdir()) == []


@pytest.mark.requirement("SPOT-16794")
def test_playlist_scopes_accept_a_token_cached_before_recently_played(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """[if] a token cached with only the playlist scopes blocks playlist reads [then] daemon import and sync fail, [else stop]."""
    import time

    monkeypatch.delenv("SPOTIFY_CLIENT_ID", raising=False)

    pytest.importorskip("spotipy")
    from apps.spotify.client import PLAYLIST_SCOPES, ReauthorizationRequired

    client_id_path = tmp_path / "spotify-client.json"
    client_id_path.write_text(json.dumps({"client_id": "a" * 32}), encoding="utf-8")
    token_path = tmp_path / "token.json"
    token_path.write_text(
        json.dumps(
            {
                "access_token": "x",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "playlist-read-private playlist-read-collaborative",
                "expires_at": int(time.time()) + 3600,
                "refresh_token": "r",
            }
        ),
        encoding="utf-8",
    )
    kwargs = {"interactive": False, "client_id_path": client_id_path, "token_path": token_path}
    assert SpotifyClient.from_saved(scope=PLAYLIST_SCOPES, **kwargs) is not None
    with pytest.raises(ReauthorizationRequired):
        SpotifyClient.from_saved(**kwargs)
