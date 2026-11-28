"""B2BDECKS-01..03: the THEIR DECKS tab's server half (deck artwork, the CLI snapshot, the fixture).

Real HTTP throughout, as in ``test_b2b_peer.py``: the "other laptop" is a second FastAPI app
on a loopback port, its deck's track is a real MP3 carrying a real JPEG (the CAT-05 fixture
pair's MP3 with a Pillow-encoded JPEG embedded), and the proxy fetches it over the wire.

[if] a deck has a track with embedded art [then] /now-playing/artwork/{deck} serves those exact bytes, [else stop].
[if] the deck is empty or the track has no art [then] 404 no_track / no_artwork, never a placeholder image, [else stop].
[if] the peer's deck has art [then] /peer/artwork/{deck} relays the same bytes as an image, [else stop].
[if] the peer's deck has no art, no peer is set, or the peer is down [then] 404 peer_no_artwork / 409 / 502, [else stop].
[if] the listener or door is asked for deck 5, a track id or a traversal [then] it is not forwarded, [else stop].
[if] the frontend's peer-answer fixture drifts from what the real shaper emits [then] fail, [else stop].
[if] opendj b2b_peer prints the peer [then] it shows EQ, filter, fader, side, crossfader, FX and speakers, [else stop].
"""

from __future__ import annotations

import io
import json
import shutil
from pathlib import Path
from time import monotonic
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from apps.adapters.rekordbox import config as rb_config
from apps.b2b_pairing import peer_listener
from apps.b2b_session.on_air import OnAirContext
from apps.b2b_session.peer_build import build_stamp, compare_builds
from apps.b2b_session.peer_now_playing import shape_now_playing
from apps.shared.state import db as state_db
from apps.webui.server.routes import b2b_peer
from apps.webui.server.sqlite_backend import make_backend
from tests.support.embed_picture import with_id3_apic
from tests.webui.test_b2b_peer import _free_port, served  # noqa: F401  (fixture re-export)

pytestmark = [
    pytest.mark.requirement("B2BDECKS-01"),
    pytest.mark.requirement("B2BDECKS-02"),
    pytest.mark.requirement("B2BDECKS-03"),
]

REPO = Path(__file__).resolve().parents[2]
FIXTURE_JSON = REPO / "apps/webui/frontend/tests/unit/fixtures/their-decks-peer-answer.json"
MP3 = REPO / "tests/fixtures/phase7-dedup/src-320.mp3"
ART_SID = "a" * 40
NO_ART_SID = "b" * 40


class _FlagsOn:
    def enabled(self, flag_id: str) -> bool:
        assert flag_id == "link.tempo_sync"
        return True


# ---------------------------------------------------------------- the stream-format fixture


def _strip(deck_id: int, **over: Any) -> dict[str, Any]:
    """One mixer strip as ``buildUiMirror`` publishes it (ui-mirror.ts ``mixer.channels``)."""
    return {
        "deck_id": deck_id,
        "trim": 0.5,
        "eq_high": 0.5,
        "eq_mid": 0.5,
        "eq_low": 0.5,
        "filter": 0.5,
        "fader": 1.0,
        "assign": "A",
        "cue_enabled": False,
        "stem_eq_mode": False,
        **over,
    }


def peer_mirror() -> dict[str, Any]:
    """The partner page's ui-mirror: deck 1 playing and on air on side A with the bass cut,
    deck 2 cued on side B with its fader down and a high-pass, decks 3 and 4 empty."""
    playing = {
        "stable_id": "sid-their-1",
        "title": "Night Drive",
        "artist": "Peter K",
        "key": "8A",
        "bpm": 124.0,
        "effective_bpm": 125.0,
        "position": {"ms": 95_000, "bars_beats": "50.2", "phrase": 6},
        "playing": True,
        "duration_ms": 372_000,
        "beat_at_position": 197.0,
        "level_peak": 0.5,
    }
    cued = {
        "stable_id": "sid-their-2",
        "title": "Second Wind",
        "artist": "Mara",
        "key": "9A",
        "bpm": 126.0,
        "effective_bpm": 125.0,
        "position": {"ms": 32_000, "bars_beats": "17.1", "phrase": 2},
        "playing": False,
        "duration_ms": 301_000,
        "beat_at_position": 64.0,
        "level_peak": 0.0,
    }
    empty = {
        "stable_id": None,
        "title": None,
        "artist": None,
        "key": None,
        "bpm": None,
        "effective_bpm": None,
        "position": {"ms": 0, "bars_beats": None, "phrase": None},
        "playing": False,
    }
    return {
        "master_deck": 1,
        "decks": {"1": playing, "2": cued, "3": empty, "4": empty},
        "mixer": {
            "crossfader": 0.3,
            "master": 0.9,
            "channels": {
                # LINKAIR-01: on_air_gain is fader x the page crossfader law (0.9 x cos(0.3 pi / 2)).
                "1": _strip(1, eq_low=0.1, eq_high=0.62, fader=0.9, assign="A", on_air_gain=0.801938),
                "2": _strip(2, fader=0.0, assign="B", filter=0.8, on_air_gain=0.0),
            },
        },
        "beat_fx": {
            "enabled": True,
            "effect": "echo",
            "beats": 0.5,
            "level": 0.6,
            "available": True,
            "spliced": True,
            "tempo_bpm": 125.0,
        },
        "link_session": {"take_over": {"role": "on_air", "took_seq": 3, "peer_id": "dev-peter"}},
        # B2BROOM-02: what the partner page applied to its room path (room-speakers.svelte.ts).
        "room_output": {"speakers_on": True, "room_path": "room_only"},
    }


def _route_extras(decks: list[dict[str, Any]]) -> None:
    """The four keys ``build_now_playing`` adds per deck with ``with_overview=0``."""
    for deck in decks:
        deck.update({"overview": None, "overview_error": None, "overview_hash": None})


def proxy_answer() -> dict[str, Any]:
    """What ``GET /api/v1/b2b/peer/now-playing`` answers for ``peer_mirror`` at a fixed age."""
    peer = shape_now_playing(
        peer_mirror(),
        0.25,
        "Peter",
        b2b_peer.MAX_MIRROR_AGE_S,
        OnAirContext.from_mirror(peer_mirror(), link_joined=True),
    )
    _route_extras(peer["decks"])
    # LINKROLE-01: the peer's route echoes the reader's claim; LINKROLE-02: the reader's verdict.
    peer["link_claim_received"] = True
    # LINKBUILD-01: the peer stamps its build; the reader compares it with its own (here the same).
    peer["build"] = build_stamp(git_sha="abc1234", app_version="1.0.0-alpha.2", identity_error=None)
    liveness = {"live": True, "age_ms": peer["mirror_age_ms"], "max_age_ms": 3000.0}
    return {
        "peer_url": "http://127.0.0.1:17711",
        "rtt_ms": 14.0,
        "peer": peer,
        "liveness": liveness,
        "peer_build": compare_builds(peer["build"], peer["build"]),
    }


def write_fixture() -> None:
    """Regenerate the frontend fixture: python -c 'from tests.webui.test_b2b_their_decks import write_fixture; write_fixture()'."""
    FIXTURE_JSON.write_text(json.dumps(proxy_answer(), indent="\t", sort_keys=True) + "\n")


def test_frontend_fixture_is_what_the_real_shaper_emits() -> None:
    committed = json.loads(FIXTURE_JSON.read_text())
    assert committed == json.loads(json.dumps(proxy_answer())), (
        "their-decks-peer-answer.json drifted from shape_now_playing; regenerate with write_fixture()"
    )


def test_fixture_deck_keys_are_exactly_the_live_routes_keys() -> None:
    """No invented field: every key the fixture carries is one the real route answers, and none is missing."""
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _FlagsOn()
    app.state.ui_mirror = peer_mirror()
    app.state.ui_mirror_received_monotonic = monotonic()
    live = TestClient(app).get("/api/v1/b2b/now-playing").json()
    fixture = proxy_answer()["peer"]
    assert set(fixture) == set(live)
    assert [set(d) for d in fixture["decks"]] == [set(d) for d in live["decks"]]
    # Control: the fixture really carries the mix, so the key check is not vacuous.
    assert fixture["decks"][0]["eq"] == {"low": 0.1, "mid": 0.5, "high": 0.62}
    assert fixture["master_fx"] == [{"name": "echo", "on": True, "beats": 0.5, "level": 0.6}]
    assert fixture["room"] == {"speakers_on": True, "room_path": "room_only"}


# ---------------------------------------------------------------- deck artwork, real bytes


@pytest.fixture(scope="module")
def jpeg_bytes() -> bytes:
    """A real JPEG encoded by Pillow (the rb-usb-export cover set is an off-repo fixture)."""
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (155, 123, 240)).save(buffer, format="JPEG")
    data = buffer.getvalue()
    assert data[:2] == b"\xff\xd8"
    return data


def _insert_track(state_path: Path, stable_id: str, file_path: Path) -> None:
    conn = state_db.open_rw(state_path)
    try:
        conn.execute(
            "INSERT INTO tracks (stable_id, stable_id_tier, duration_ms, file_path, created_at, updated_at) "
            "VALUES (?, 'inferred', 240000, ?, '2026-01-01', '2026-01-01')",
            (stable_id, str(file_path)),
        )
        conn.commit()
    finally:
        conn.close()


def _deck(stable_id: str | None) -> dict[str, Any]:
    return {
        "stable_id": stable_id,
        "title": "Art Fixture",
        "artist": "Someone",
        "key": "8A",
        "bpm": 124.0,
        "effective_bpm": 124.0,
        "position": {"ms": 1000},
        "playing": True,
        "duration_ms": 240_000,
        "beat_at_position": 2.0,
    }


@pytest.fixture
def peer_app(tmp_path: Path, jpeg_bytes: bytes, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The other laptop: deck 1 has a track with a real embedded cover, deck 2 one without, deck 3 empty."""
    with_art = tmp_path / "with art.mp3"
    with_art.write_bytes(with_id3_apic(MP3.read_bytes(), jpeg_bytes))
    no_art = tmp_path / "no art.mp3"
    shutil.copy2(MP3, no_art)
    state_path = tmp_path / "state.db"
    _insert_track(state_path, ART_SID, with_art)
    _insert_track(state_path, NO_ART_SID, no_art)
    monkeypatch.setattr(rb_config, "STATE_DB", state_path)
    monkeypatch.setattr(rb_config, "MASTER_PLAIN_DB", tmp_path / "absent.db")
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _FlagsOn()
    app.state.backend = make_backend(state_path)
    app.state.ui_mirror = {"master_deck": 1, "decks": {"1": _deck(ART_SID), "2": _deck(NO_ART_SID), "3": _deck(None)}}
    app.state.ui_mirror_received_monotonic = monotonic()
    return app


def _local_app() -> FastAPI:
    app = FastAPI()
    app.include_router(b2b_peer.router, prefix="/api/v1")
    app.state.feature_flags = _FlagsOn()
    return app


def test_local_deck_artwork_serves_the_real_cover(peer_app: FastAPI, jpeg_bytes: bytes) -> None:
    client = TestClient(peer_app)
    ok = client.get("/api/v1/b2b/now-playing/artwork/1")
    assert ok.status_code == 200, ok.text
    assert ok.headers["content-type"] == "image/jpeg" and ok.content == jpeg_bytes
    no_art = client.get("/api/v1/b2b/now-playing/artwork/2")
    assert (no_art.status_code, no_art.json()["detail"]["code"]) == (404, "no_artwork")
    empty = client.get("/api/v1/b2b/now-playing/artwork/3")
    assert (empty.status_code, empty.json()["detail"]["code"]) == (404, "no_track")
    absent = client.get("/api/v1/b2b/now-playing/artwork/4")
    assert (absent.status_code, absent.json()["detail"]["code"]) == (404, "no_track")
    assert client.get("/api/v1/b2b/now-playing/artwork/5").status_code == 422


def test_local_deck_artwork_without_a_page_is_503() -> None:
    answer = TestClient(_local_app()).get("/api/v1/b2b/now-playing/artwork/1")
    assert (answer.status_code, answer.json()["detail"]["code"]) == (503, "no_ui_mirror")


def test_peer_artwork_relays_the_real_bytes_over_http(peer_app: FastAPI, served: Any, jpeg_bytes: bytes) -> None:  # noqa: F811
    peer_url = served(peer_app)
    client = TestClient(_local_app())
    assert client.get("/api/v1/b2b/peer/artwork/1").json()["detail"]["code"] == "no_peer_url"
    client.put("/api/v1/b2b/peer", json={"url": peer_url})
    ok = client.get("/api/v1/b2b/peer/artwork/1", params={"track": ART_SID})
    assert ok.status_code == 200, ok.text
    assert ok.headers["content-type"] == "image/jpeg" and ok.content == jpeg_bytes
    for deck in (2, 3):
        missing = client.get(f"/api/v1/b2b/peer/artwork/{deck}")
        assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "peer_no_artwork")
    client.put("/api/v1/b2b/peer", json={"url": f"http://127.0.0.1:{_free_port()}"})
    down = client.get("/api/v1/b2b/peer/artwork/1")
    assert (down.status_code, down.json()["detail"]["code"]) == (502, "peer_unreachable")


def test_peer_now_playing_still_answers_through_the_shared_fetch(peer_app: FastAPI, served: Any) -> None:  # noqa: F811
    """Control for the ``_peer_get`` refactor: the deck JSON route is unchanged."""
    client = TestClient(_local_app())
    client.put("/api/v1/b2b/peer", json={"url": served(peer_app)})
    body = client.get("/api/v1/b2b/peer/now-playing").json()
    assert [d["stable_id"] for d in body["peer"]["decks"]] == [ART_SID, NO_ART_SID]


_ADMIT_TOKEN = b"Bearer artwork-fixture-token"


def _admit(raw_path: str) -> str | tuple[int, bytes]:
    """The listener's (and the paired door's) shared admission for one GET."""
    return peer_listener.admit_peer_read(raw_path, "GET", _ADMIT_TOKEN.decode(), _ADMIT_TOKEN, b"no")


@pytest.mark.parametrize("deck", ["1", "2", "3", "4"])
def test_listener_forwards_only_loaded_deck_artwork(deck: str) -> None:
    path = f"/api/v1/b2b/now-playing/artwork/{deck}"
    assert _admit(path) == path
    # The allowlist takes no query on this route: a track id cannot ride along.
    assert _admit(f"{path}?track=x") == (422, b'{"detail":"unexpected or malformed query parameter"}')


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/b2b/now-playing/artwork/5",
        "/api/v1/b2b/now-playing/artwork/0",
        "/api/v1/b2b/now-playing/artwork/",
        f"/api/v1/b2b/now-playing/artwork/{ART_SID}",
        "/api/v1/b2b/now-playing/artwork/1/../../../tracks",
        f"/api/v1/tracks/{ART_SID}/artwork",
    ],
)
def test_listener_refuses_any_other_artwork_path(path: str) -> None:
    refused = _admit(path)
    assert isinstance(refused, tuple) and refused[0] == 404, refused


# ---------------------------------------------------------------- CLI snapshot (B2BDECKS-03)


def test_cli_prints_the_mix_snapshot(capsys: pytest.CaptureFixture[str]) -> None:
    from apps.opendj_cli import link_cli

    link_cli._print_peer(proxy_answer())
    out = capsys.readouterr().out
    assert "crossfader 0.30 | master FX echo ON | role on_air | speakers on" in out
    assert "deck 1: playing MASTER Night Drive - Peter K" in out
    assert "eq hi 0.62 mid 0.50 low 0.10 | filter 0.50 | fader 0.90 | xf side A | level 0.50" in out
    assert "eq hi 0.50 mid 0.50 low 0.50 | filter 0.80 | fader 0.00 | xf side B | level 0.00" in out


def test_cli_prints_dashes_for_an_older_peer_without_a_mix(capsys: pytest.CaptureFixture[str]) -> None:
    from apps.opendj_cli import link_cli

    peer = shape_now_playing(
        {"master_deck": 1, "decks": {"1": _deck(ART_SID)}},
        0.0,
        "Old",
        3.0,
        OnAirContext(link_joined=False, speakers_on=None),
    )
    link_cli._print_peer({"peer_url": "http://x", "rtt_ms": 1.0, "peer": peer})
    out = capsys.readouterr().out
    assert "crossfader -- | master FX -- | role -- | speakers --" in out
    assert "eq hi -- mid -- low -- | filter -- | fader -- | xf side -- | level --" in out
