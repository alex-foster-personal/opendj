"""SETREC-17116: the embeddable replay's bundle side (`/sets/embed` in the replay build).

Three jobs, each a CLI under ``python -m apps.sets``:

* ``replay-tracks <bundle>``: freeze, from a running engine, the read-only answers the
  embed's real components ask for (``api/``: flags, and per played track its row, /anlz,
  hot and auto cues, lyrics, stems status) plus ``tracks.json`` (what the load path puts on
  a deck). The published site rewrites those /api paths to the frozen files, so the
  components fetch exactly what the app fetched. No engine is needed to WATCH the embed.
* ``replay-demo <out>``: a two-deck demo set made only from the repo's own synthetic
  acceptance tracks (``tests/fixtures/app-acceptance``, ffmpeg-generated, no third-party
  audio), so it is safe to publish.
* ``replay-publish <bundle>``: deploy the replay build + bundle to Cloudflare Pages
  through the existing replay-share path, with iframe-friendly headers.

Requirements (mini-PRD):
  ? build_demo_bundle: replay.json + mix.m4a whose control log moves the crossfader and EQ
    through a blend, using fixture audio only.
    [if] a demo track path is outside tests/fixtures/app-acceptance [then ⛔️]
    [if] the demo crossfader never leaves 0 [then ⛔️]
  ? write_embed_snapshot: one entry per played stable id, straight from the engine API,
    with the owner's file paths removed.
    [if] an engine 404 for a played track is skipped silently [then ⛔️]
    [if] a frozen track row still carries file_path [then ⛔️]
  ? site_headers: embed pages allow framing from any origin and are never frame-busted;
    bundle files are cached briefly, hashed assets for a year.
    [if] /sets/embed is served with X-Frame-Options [then ⛔️]
    [if] replay.json is cached immutable [then ⛔️]
"""

from __future__ import annotations

import argparse
import json
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import numpy as np

from .replay_share import (
    API_SNAPSHOT_DIR,
    MIX_FILE,
    REPLAY_JSON,
    REPLAY_KIND,
    REPLAY_SCHEMA_VERSION,
    TRACKS_JSON,
    ReplayShareError,
    _decode_mono,
    _ffmpeg,
    _run,
    publish_bundle,
    site_headers,
    three_band_waveform,
)
from .replay_share import (
    CFG as SHARE_CFG,
)

TRACKS_KIND: Final[str] = "open_dj.replay_tracks"
REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[2]
FIXTURE_LIBRARY: Final[Path] = REPO_ROOT / "tests" / "fixtures" / "app-acceptance" / "library"


class CFG:
    """Every tunable of the embed bundle in one place."""

    MIX_RATE_HZ: Final[int] = 44100
    DEMO_TITLE: Final[str] = "Open DJ demo blend (synthetic fixture tracks)"
    DEMO_A: Final[Path] = FIXTURE_LIBRARY / "04-acceptance-kick-124.mp3"
    DEMO_B: Final[Path] = FIXTURE_LIBRARY / "05-acceptance-a-minor.mp3"
    DEMO_LEN_S: Final[float] = 40.0
    DEMO_B_START_S: Final[float] = 8.0
    DEMO_A_STOP_S: Final[float] = 32.0
    API_TIMEOUT_S: Final[float] = 20.0
    #: Read-only engine answers the embed's real components ask for, frozen into the bundle
    #: (served back by `_redirects` rewrites). Never /settings (it names the host) and never audio.
    GLOBAL_ENDPOINTS: Final[tuple[str, ...]] = (
        "flags",
        "entitlements",
        "analysis/source",
        "perf-tier",
        "tracks/lyrics-cached-ids",
    )
    TRACK_ENDPOINTS: Final[tuple[str, ...]] = (
        "tracks/{sid}",
        "tracks/{sid}/anlz",
        "tracks/{sid}/hot-cues",
        "tracks/{sid}/auto-cues",
        "tracks/{sid}/lyrics/words",
        "tracks/{sid}/stems",
        "tracks/{sid}/tempo-stability",
        "tracks/{sid}/rb-meta",
        "beatgrid-flags/{sid}/audio-fit",
    )
    #: Fields (flags, track rows) that describe the owner's disk, not the music: dropped before publishing.
    PRIVATE_FIELDS: Final[frozenset[str]] = frozenset({"path", "file_path", "source_path", "folder", "location"})


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoDeck:
    deck: int
    path: Path
    stable_id: str
    title: str
    start_t: float
    end_t: float


def _decode_stereo(path: Path) -> np.ndarray:
    proc = _run(
        [
            _ffmpeg(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-ac",
            "2",
            "-ar",
            str(CFG.MIX_RATE_HZ),
            "-f",
            "f32le",
            "-",
        ],
        f"ffmpeg decode {path.name}",
    )
    return np.frombuffer(proc.stdout, dtype="<f4").reshape(-1, 2)


def _demo_controls() -> list[dict[str, Any]]:
    """The recorded moves: deck 2 starts, the crossfader walks over while deck 1's low EQ drops."""
    events: list[dict[str, Any]] = []

    def ev(t: float, control: str, value: Any, deck: int | None) -> None:
        events.append({"t": round(t, 3), "control": control, "value": value, "kind": "set", "deck": deck})

    ev(0.0, "deck.1.seek_ms", 0.0, 1)
    ev(0.0, "deck.1.play", True, 1)
    ev(CFG.DEMO_B_START_S, "deck.2.seek_ms", 0.0, 2)
    ev(CFG.DEMO_B_START_S, "deck.2.play", True, 2)
    for i in range(25):  # crossfader 0 -> 1 over 12..24 s
        ev(12.0 + i * 0.5, "mixer.crossfader", round(i / 24, 4), None)
    for i in range(9):  # deck 1 low EQ 0.5 -> 0.1 over 14..18 s
        ev(14.0 + i * 0.5, "deck.1.eq.low", round(0.5 - 0.05 * i, 4), 1)
    for i, v in enumerate((0.5, 0.4, 0.3, 0.25, 0.3, 0.4, 0.5)):  # deck 2 filter dip 26..29 s
        ev(26.0 + i * 0.5, "deck.2.filter", v, 2)
    ev(CFG.DEMO_A_STOP_S, "deck.1.play", False, 1)
    return sorted(events, key=lambda e: e["t"])


def _crossfader_at(controls: list[dict[str, Any]], times: np.ndarray) -> np.ndarray:
    xs = [(e["t"], float(e["value"])) for e in controls if e["control"] == "mixer.crossfader"]
    return np.interp(times, [t for t, _ in xs], [v for _, v in xs], left=0.0, right=1.0)


def _render_demo_mix(decks: list[DemoDeck], controls: list[dict[str, Any]], out: Path) -> float:
    """Sum the two decks under an equal-power crossfader and encode AAC. EQ and filter are visual only."""
    n = int(CFG.DEMO_LEN_S * CFG.MIX_RATE_HZ)
    mix = np.zeros((n, 2), dtype=np.float32)
    x = _crossfader_at(controls, np.arange(n) / CFG.MIX_RATE_HZ)
    gains = {1: np.cos(x * np.pi / 2), 2: np.sin(x * np.pi / 2)}
    for d in decks:
        audio = _decode_stereo(d.path)
        start, end = int(d.start_t * CFG.MIX_RATE_HZ), min(n, int(d.end_t * CFG.MIX_RATE_HZ))
        take = min(end - start, audio.shape[0])
        mix[start : start + take] += audio[:take] * gains[d.deck][start : start + take, None]
    peak = float(np.abs(mix).max()) or 1.0
    mix *= 0.89 / peak
    with tempfile.TemporaryDirectory(prefix="odj-demo-mix-") as tmp:
        raw = Path(tmp) / "mix.f32"
        raw.write_bytes(mix.astype("<f4").tobytes())
        _run(
            [
                _ffmpeg(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "f32le",
                "-ar",
                str(CFG.MIX_RATE_HZ),
                "-ac",
                "2",
                "-i",
                str(raw),
                "-c:a",
                "aac",
                "-b:a",
                SHARE_CFG.AAC_BITRATE,
                "-movflags",
                "+faststart",
                str(out),
            ],
            "ffmpeg encode demo mix",
        )
    return n / CFG.MIX_RATE_HZ


# ---------------------------------------------------------------------------
# public
# ---------------------------------------------------------------------------


def build_demo_bundle(out_dir: Path, stable_id_a: str, stable_id_b: str) -> Path:
    """Write a publishable two-deck demo bundle from the repo's synthetic fixture tracks."""
    decks = [
        DemoDeck(1, CFG.DEMO_A, stable_id_a, "Acceptance Kick 124", 0.0, CFG.DEMO_A_STOP_S),
        DemoDeck(2, CFG.DEMO_B, stable_id_b, "Acceptance A Minor", CFG.DEMO_B_START_S, CFG.DEMO_LEN_S),
    ]
    for d in decks:
        if FIXTURE_LIBRARY not in d.path.resolve().parents:
            raise ReplayShareError(f"demo audio must come from {FIXTURE_LIBRARY}, got {d.path}")
    out_dir.mkdir(parents=True, exist_ok=True)
    controls = _demo_controls()
    duration = _render_demo_mix(decks, controls, out_dir / MIX_FILE)
    plays = [
        {
            "deck": d.deck,
            "stable_id": d.stable_id,
            "title": d.title,
            "artist": "Open DJ Fixture",
            "start_t": d.start_t,
            "end_t": d.end_t,
            "track_start_ms": 0.0,
            "duration_ms": round((d.end_t - d.start_t) * 1000.0),
            "inferred": False,
        }
        for d in decks
    ]
    initial = {"mixer.crossfader": 0.0, "deck.1.fader": 1.0, "deck.2.fader": 1.0}
    doc = {
        "kind": REPLAY_KIND,
        "v": REPLAY_SCHEMA_VERSION,
        "title": CFG.DEMO_TITLE,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "audio": {"file": MIX_FILE, "duration_s": round(duration, 3), "set_offset_s": 0.0},
        "plays": plays,
        "initial": initial,
        "controls": controls,
        "captured_controls": sorted({c["control"] for c in controls} | set(initial)),
        "waveform": three_band_waveform(
            _decode_mono(out_dir / MIX_FILE), SHARE_CFG.WAVEFORM_RATE_HZ, SHARE_CFG.WAVEFORM_HOP_S
        ),
    }
    (out_dir / REPLAY_JSON).write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    return out_dir


def _get_json(url: str) -> Any:
    try:
        with urllib.request.urlopen(url, timeout=CFG.API_TIMEOUT_S) as res:
            return json.load(res)
    except urllib.error.HTTPError as exc:
        raise ReplayShareError(f"GET {url} answered {exc.code}") from exc


def _snapshot_path(bundle_dir: Path, api_path: str) -> Path:
    return bundle_dir / API_SNAPSHOT_DIR / (api_path.removeprefix("/api/").strip("/") + ".json")


def _freeze(bundle_dir: Path, api_base: str, api_path: str, played: frozenset[str]) -> Any:
    body = _get_json(f"{api_base}{api_path}")
    if isinstance(body, dict):
        body = {k: v for k, v in body.items() if k not in CFG.PRIVATE_FIELDS}
        # A library-wide id list (lyrics-cached-ids) publishes only the tracks this replay plays.
        if isinstance(body.get("stable_ids"), list):
            body["stable_ids"] = [sid for sid in body["stable_ids"] if sid in played]
    out = _snapshot_path(bundle_dir, api_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(body, separators=(",", ":")), encoding="utf-8")
    return body


def write_embed_snapshot(bundle_dir: Path, api_base: str) -> Path:
    """Freeze the engine answers the embed reads (``api/``) and write ``tracks.json`` for every played track."""
    base = api_base.rstrip("/")
    doc = json.loads((bundle_dir / REPLAY_JSON).read_text(encoding="utf-8"))
    ids = sorted({p["stable_id"] for p in doc["plays"] if p.get("stable_id")})
    played = frozenset(ids)
    for endpoint in CFG.GLOBAL_ENDPOINTS:
        _freeze(bundle_dir, base, f"/api/v1/{endpoint}", played)
    tracks: dict[str, Any] = {}
    for sid in ids:
        quoted = urllib.parse.quote(sid, safe="")
        frozen = {
            ep: _freeze(bundle_dir, base, "/api/v1/" + ep.format(sid=quoted), played) for ep in CFG.TRACK_ENDPOINTS
        }
        track, hot_cues, stems = frozen["tracks/{sid}"], frozen["tracks/{sid}/hot-cues"], frozen["tracks/{sid}/stems"]
        tracks[sid] = {
            "title": track.get("title"),
            "artist": track.get("artist"),
            "bpm": track.get("bpm"),
            "key": track.get("key"),
            "duration_ms": track.get("duration_ms"),
            "anlz": frozen["tracks/{sid}/anlz"],
            "hot_cues": hot_cues,
            "stems": {"status": stems.get("status"), "message": stems.get("message")},
        }
    path = bundle_dir / TRACKS_JSON
    path.write_text(
        json.dumps({"kind": TRACKS_KIND, "v": 1, "tracks": tracks}, separators=(",", ":")), encoding="utf-8"
    )
    return path


def embed_url(share_url: str) -> str:
    return share_url.removesuffix("/sets/watch") + "/sets/embed"


def iframe_snippet(url: str, height_px: int = 330) -> str:
    """The blog snippet: a framed embed that resizes itself from the page's height message."""
    origin = "/".join(url.split("/")[:3])
    return (
        f'<iframe id="odj-replay" src="{url}" title="Open DJ set replay" '
        f'style="width:100%;height:{height_px}px;border:0" loading="lazy" allow="autoplay" '
        'sandbox="allow-scripts allow-same-origin allow-popups"></iframe>\n'
        "<script>addEventListener('message',e=>{"
        f"if(e.origin==='{origin}'&&e.data&&e.data.type==='odj-embed-height')"
        "document.getElementById('odj-replay').style.height=e.data.height+'px'})</script>"
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cli_demo(args: argparse.Namespace) -> int:
    out = build_demo_bundle(Path(args.out), args.stable_id_a, args.stable_id_b)
    print(f"[OK] demo bundle {out}")
    return 0


def _cli_tracks(args: argparse.Namespace) -> int:
    print(f"[OK] {write_embed_snapshot(Path(args.bundle), args.engine)}")
    return 0


def _cli_publish(args: argparse.Namespace) -> int:
    url = embed_url(publish_bundle(Path(args.bundle), token=args.token))
    print(url)
    print(iframe_snippet(url))
    return 0


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    demo = sub.add_parser("replay-demo", help="build a publishable demo replay from the synthetic fixture tracks")
    demo.add_argument("out")
    demo.add_argument("--stable-id-a", required=True, help="library stable id of the deck 1 fixture track")
    demo.add_argument("--stable-id-b", required=True, help="library stable id of the deck 2 fixture track")
    demo.set_defaults(func=_cli_demo)
    tracks = sub.add_parser("replay-tracks", help="write tracks.json (deck waveforms) for the embeddable replay")
    tracks.add_argument("bundle")
    tracks.add_argument("--engine", required=True, help="running engine base URL, e.g. http://127.0.0.1:8765")
    tracks.set_defaults(func=_cli_tracks)
    pub = sub.add_parser("replay-publish", help="publish an existing replay bundle dir to Cloudflare Pages")
    pub.add_argument("bundle")
    pub.add_argument("--token", default=None, help="Pages branch alias (default: a new random token)")
    pub.set_defaults(func=_cli_publish)


__all__ = [
    "CFG",
    "TRACKS_JSON",
    "add_parser",
    "build_demo_bundle",
    "embed_url",
    "iframe_snippet",
    "site_headers",
    "write_embed_snapshot",
]
