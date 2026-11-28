"""Hosted replay of a recorded pairing or set (SETREC-13 watch mode, KISS v1).

A *pairing* here is one recorded transition: the stretch of a recorded set
where the outgoing track and the incoming track overlap, with a lead-in and a
tail either side. This module turns a recorded session (or one pairing of it)
into a static bundle a browser can replay with no backend and no engine:

  * ``mix.m4a``      -- the recorded master mix for the window (AAC, ffmpeg)
  * ``replay.json``  -- deck plays, the control-event log on the audio clock,
                        and a three-band waveform of the mix

and publishes it next to the ``VITE_ODJ_MODE=replay`` player build as one
Cloudflare Pages branch deploy, so the share link is an unguessable subdomain.

Timing. Control-event ``sample`` is a frame index into the recorded audio, so
its audio time is ``sample / sample_rate``. Timeline ``timestamp_s`` is set
time; the audio starts at the first segment's set time (manifest ``start_t_s``
when the set was stopped cleanly, else the segment's UTC name).

Deck playheads are recorded only when transport control events exist. Older
recordings carry only ``track_loaded`` rows; for those the player draws a deck
progress line inferred from the row's ``audible_s`` at 1x speed, and the bundle
says so (``inferred: true``). Nothing else is invented: a control with no
recorded event is listed as not captured, never given a default value.

Requirements (docstring PRD):
  ✔︎ pairings come from consecutive ``track_loaded`` rows (REQ SETREC-PAIRSHARE)
      [if] a set has N plays [then] it has N-1 pairings, each from deck A's play to deck B's
      [if] the window would start before the audio [then] it is clamped to 0
      [if] the pairing index is out of range [then ⛔️ PairingNotFound]
  ✔︎ the bundle carries the control-event log on the window's own clock
      [if] a control event falls inside the window [then] its t is audio_t - window.start_s
      [if] a control event is before the window [then] it is folded into ``initial`` (last value wins)
      [if] the session has no audio segment [then ⛔️ ReplayShareError]
  ✔︎ publishing is a Pages branch deploy on an unguessable token
      [if] the token is shorter than 24 chars or not [a-z0-9] [then ⛔️ ReplayShareError]
      [if] the player build is missing [then ⛔️ ReplayShareError naming the build command]
      [if] wrangler exits non-zero [then ⛔️ ReplayShareError with its output]
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import numpy as np

from apps.shared.ffmpeg import FfmpegUnavailable, resolve_ffmpeg_including_homebrew
from apps.shared.state.tracklist_hidden import HIDDEN_LABEL

from . import paths as sets_paths
from .manifest import read_manifest
from .record_recorder import _segment_start_from_name
from .state import SetsState

REPLAY_KIND: Final[str] = "open_dj.replay"
REPLAY_SCHEMA_VERSION: Final[int] = 1
REPLAY_JSON: Final[str] = "replay.json"
MIX_FILE: Final[str] = "mix.m4a"
#: SETREC-17116: optional deck-track sidecar the embeddable replay reads (apps/sets/replay_embed.py).
TRACKS_JSON: Final[str] = "tracks.json"
#: SETREC-17116: frozen read-only engine answers, served at their /api paths by `_redirects`.
API_SNAPSHOT_DIR: Final[str] = "api"
#: Where the published site keeps them (a leading underscore keeps them off the SPA's routes).
API_SITE_DIR: Final[str] = "_api"


class CFG:
    """Every tunable of the hosted replay in one place."""

    LEAD_IN_S: Final[float] = 30.0
    TAIL_S: Final[float] = 30.0
    AAC_BITRATE: Final[str] = "160k"
    #: Cloudflare Pages refuses any single file over 25 MiB; keep a margin.
    MAX_ASSET_BYTES: Final[int] = 24 * 1024 * 1024
    WAVEFORM_RATE_HZ: Final[int] = 11025
    WAVEFORM_HOP_S: Final[float] = 0.02
    #: Band edges (Hz) for the app-style three-colour waveform.
    LOW_MAX_HZ: Final[float] = 250.0
    MID_MAX_HZ: Final[float] = 2500.0
    PAGES_PROJECT: Final[str] = os.environ.get("MDT_REPLAY_PAGES_PROJECT", "odj-replays")
    WRANGLER: Final[tuple[str, ...]] = ("npx", "--yes", "wrangler@4.148.0")
    #: Doppler project/config that holds CLOUDFLARE_API_TOKEN when the env lacks it.
    DOPPLER_SCOPE: Final[str] = os.environ.get("MDT_REPLAY_DOPPLER", "general/dev_personal")
    PLAYER_DIR: Final[Path] = Path(
        os.environ.get(
            "MDT_REPLAY_PLAYER_DIR",
            str(Path(__file__).resolve().parents[2] / "apps" / "webui" / "frontend" / "build"),
        )
    )
    TOKEN_LEN: Final[int] = 24
    #: Bundle data changes when a share is rebuilt: a short cache, revalidated.
    BUNDLE_CACHE: Final[str] = "public, max-age=300, must-revalidate"
    #: SvelteKit's hashed build output never changes under one name.
    IMMUTABLE_CACHE: Final[str] = "public, max-age=31536000, immutable"


class ReplayShareError(RuntimeError):
    """A replay bundle cannot be built or published."""


class PairingNotFound(ReplayShareError):
    """The requested pairing index does not exist in the session."""


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Play:
    """One track's audible stretch on one deck, in set time."""

    deck: int
    stable_id: str | None
    title: str
    artist: str
    start_s: float
    end_s: float
    track_start_ms: float
    duration_ms: float | None


@dataclass(frozen=True)
class Pairing:
    """One recorded transition from ``out_play`` into ``in_play``."""

    index: int
    out_play: Play
    in_play: Play
    window_start_s: float
    window_end_s: float

    def label(self) -> str:
        return f"{self.out_play.artist} - {self.out_play.title}  >  {self.in_play.artist} - {self.in_play.title}"


@dataclass
class ReplayBundle:
    """The built bundle on disk plus what the player needs to know."""

    out_dir: Path
    title: str
    duration_s: float
    control_count: int
    plays: list[dict[str, Any]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# helpers: session reading
# ---------------------------------------------------------------------------


def _session_dir(session_id: str, sets_root: Path | None) -> Path:
    root = sets_paths.resolve_sets_root(sets_root)
    path = sets_paths.session_dir(session_id, root=root)
    if not path.is_dir():
        raise ReplayShareError(f"session {session_id!r} not found under {root}")
    return path


def _state(sets_root: Path | None) -> SetsState:
    return SetsState(db_path=sets_paths.resolve_sets_root(sets_root) / "sets.db")


def _session_started_at(session_id: str, session_dir: Path, state: SetsState) -> datetime:
    row = state.get_session(session_id)
    if row is not None:
        return datetime.fromisoformat(row.started_at)
    return datetime.fromisoformat(read_manifest(session_dir).started_at)


def _segments(session_dir: Path) -> list[Path]:
    segments = sorted(sets_paths.segment_files(session_dir))
    if not segments:
        raise ReplayShareError(f"session {session_dir.name!r} has no recorded audio segment")
    return segments


def _audio_origin_s(session_dir: Path, first_segment: Path, started_at: datetime) -> float:
    """Set time (s) of the first recorded audio frame."""
    try:
        for seg in read_manifest(session_dir).mp3_segments:
            if seg.name == first_segment.name:
                return float(seg.start_t_s)
    except FileNotFoundError:
        pass
    return _segment_start_from_name(first_segment.name, started_at)


def _play_from_event(
    value: Mapping[str, Any], deck: str | None, stable_id: str | None, t: float, hidden: frozenset[str]
) -> Play | None:
    if deck is None or not str(deck).isdigit():
        return None
    audible_s = value.get("audible_s")
    position_ms = value.get("position_ms")
    if not isinstance(audible_s, int | float) or not isinstance(position_ms, int | float) or audible_s <= 0:
        return None
    is_hidden = stable_id is not None and stable_id in hidden
    duration = value.get("duration_ms")
    return Play(
        deck=int(deck),
        stable_id=None if is_hidden else stable_id,
        title=HIDDEN_LABEL if is_hidden else str(value.get("title") or "Unidentified track"),
        artist=HIDDEN_LABEL if is_hidden else str(value.get("artist") or ""),
        start_s=float(t),
        end_s=float(t) + float(audible_s),
        track_start_ms=max(0.0, float(position_ms) - float(audible_s) * 1000.0),
        duration_ms=float(duration) if isinstance(duration, int | float) else None,
    )


def session_plays(
    session_id: str, *, sets_root: Path | None = None, hidden: frozenset[str] = frozenset()
) -> list[Play]:
    """Every audible play of the session in set-time order."""
    _session_dir(session_id, sets_root)
    events = _state(sets_root).fetch_events(session_id, action="track_loaded")
    plays = [_play_from_event(e.value, e.deck, e.track_stable_id, e.timestamp_s, hidden) for e in events]
    return sorted((p for p in plays if p is not None), key=lambda p: p.start_s)


def session_pairings(
    session_id: str, *, sets_root: Path | None = None, hidden: frozenset[str] = frozenset()
) -> list[Pairing]:
    """One :class:`Pairing` per consecutive pair of plays."""
    plays = session_plays(session_id, sets_root=sets_root, hidden=hidden)
    out: list[Pairing] = []
    for index, (a, b) in enumerate(itertools.pairwise(plays)):
        start = max(0.0, b.start_s - CFG.LEAD_IN_S)
        end = max(a.end_s, b.start_s) + CFG.TAIL_S
        out.append(Pairing(index=index, out_play=a, in_play=b, window_start_s=start, window_end_s=end))
    return out


def _control_rows(session_id: str, state: SetsState) -> list[dict[str, Any]]:
    rows = [
        {
            "audio_t": ev.sample / ev.sample_rate,
            "control": ev.control,
            "value": ev.value,
            "kind": ev.kind,
            "deck": ev.deck,
            "source": ev.source,
        }
        for ev in state.list_control_events(session_id)
    ]
    return sorted(rows, key=lambda r: r["audio_t"])


def fold_controls(
    rows: Sequence[Mapping[str, Any]], start_s: float, end_s: float
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Split audio-clock rows into the state at ``start_s`` and the events inside the window.

    ``set`` rows before the window fold into ``initial`` (last value wins);
    ``trigger`` rows before the window are edges and are dropped.
    """
    initial: dict[str, Any] = {}
    events: list[dict[str, Any]] = []
    for row in rows:
        t = float(row["audio_t"])
        if t < start_s:
            if row["kind"] == "set":
                initial[str(row["control"])] = row["value"]
            continue
        if t > end_s:
            break
        events.append(
            {
                "t": round(t - start_s, 4),
                "control": row["control"],
                "value": row["value"],
                "kind": row["kind"],
                "deck": row["deck"],
            }
        )
    return initial, events


# ---------------------------------------------------------------------------
# helpers: audio + waveform
# ---------------------------------------------------------------------------


def _ffmpeg() -> str:
    try:
        return resolve_ffmpeg_including_homebrew()
    except FfmpegUnavailable as exc:
        raise ReplayShareError(f"the hosted replay encodes the mix with ffmpeg: {exc}") from exc


def _run(cmd: Sequence[str], what: str) -> subprocess.CompletedProcess[bytes]:
    proc = subprocess.run(list(cmd), capture_output=True, check=False)
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace")[-1500:]
        raise ReplayShareError(f"{what} failed (exit {proc.returncode}): {tail}")
    return proc


def encode_mix_window(
    segments: Sequence[Path],
    start_s: float,
    end_s: float,
    out: Path,
    *,
    max_asset_bytes: int | None = CFG.MAX_ASSET_BYTES,
) -> float:
    """Concat ``segments`` and encode audio ``[start_s, end_s]`` to AAC at ``out``; return its duration.

    ``max_asset_bytes`` is the static-host cap; ``None`` for a bundle that never leaves this machine.
    """
    ffmpeg = _ffmpeg()
    with tempfile.TemporaryDirectory(prefix="odj-replay-") as tmp:
        listing = Path(tmp) / "segments.txt"
        listing.write_text(
            "".join(f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'\n" for p in segments),
            encoding="utf-8",
        )
        _run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(listing),
                "-ss",
                f"{start_s:.3f}",
                "-to",
                f"{end_s:.3f}",
                "-vn",
                "-c:a",
                "aac",
                "-b:a",
                CFG.AAC_BITRATE,
                "-movflags",
                "+faststart",
                str(out),
            ],
            "ffmpeg encode",
        )
    size = out.stat().st_size
    if max_asset_bytes is not None and size > max_asset_bytes:
        raise ReplayShareError(
            f"{out.name} is {size} bytes, over the {max_asset_bytes}-byte static asset limit: share a shorter window"
        )
    return _decoded_duration_s(out)


def _decode_mono(path: Path) -> np.ndarray:
    proc = _run(
        [
            _ffmpeg(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            str(CFG.WAVEFORM_RATE_HZ),
            "-f",
            "f32le",
            "-",
        ],
        "ffmpeg decode",
    )
    return np.frombuffer(proc.stdout, dtype="<f4")


def _decoded_duration_s(path: Path) -> float:
    samples = _decode_mono(path)
    if samples.size == 0:
        raise ReplayShareError(f"{path.name} decoded to no audio: the window holds no recorded audio")
    return samples.size / CFG.WAVEFORM_RATE_HZ


def three_band_waveform(samples: np.ndarray, rate: int, hop_s: float) -> dict[str, Any]:
    """Peak-normalised low/mid/high energy per hop, 0..255, for the app-style coloured waveform."""
    hop = max(1, round(rate * hop_s))
    frames = samples.size // hop
    if frames == 0:
        raise ReplayShareError("waveform window is shorter than one hop")
    block = samples[: frames * hop].reshape(frames, hop) * np.hanning(hop)
    spectrum = np.abs(np.fft.rfft(block, axis=1))
    freqs = np.fft.rfftfreq(hop, 1.0 / rate)
    bands = {
        "low": spectrum[:, freqs < CFG.LOW_MAX_HZ].sum(axis=1),
        "mid": spectrum[:, (freqs >= CFG.LOW_MAX_HZ) & (freqs < CFG.MID_MAX_HZ)].sum(axis=1),
        "high": spectrum[:, freqs >= CFG.MID_MAX_HZ].sum(axis=1),
    }
    peak = max(float(b.max()) for b in bands.values()) or 1.0
    out: dict[str, Any] = {"hop_s": hop / rate}
    for name, values in bands.items():
        out[name] = np.clip(np.sqrt(values / peak) * 255.0, 0, 255).astype(int).tolist()
    return out


# ---------------------------------------------------------------------------
# public: build
# ---------------------------------------------------------------------------


def _play_json(play: Play, origin_s: float) -> dict[str, Any]:
    row = asdict(play)
    row["start_t"] = round(play.start_s - origin_s, 3)
    row["end_t"] = round(play.end_s - origin_s, 3)
    row["inferred"] = True
    del row["start_s"], row["end_s"]
    return row


def build_replay_bundle(
    session_id: str,
    out_dir: Path,
    *,
    pairing_index: int | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
    sets_root: Path | None = None,
    hidden: frozenset[str] = frozenset(),
    max_asset_bytes: int | None = CFG.MAX_ASSET_BYTES,
) -> ReplayBundle:
    """Write ``mix.m4a`` + ``replay.json`` for one pairing, an explicit set-time window, or the whole set."""
    session_dir = _session_dir(session_id, sets_root)
    state = _state(sets_root)
    segments = _segments(session_dir)
    started_at = _session_started_at(session_id, session_dir, state)
    audio_origin = _audio_origin_s(session_dir, segments[0], started_at)
    plays = session_plays(session_id, sets_root=sets_root, hidden=hidden)

    if pairing_index is not None:
        pairings = session_pairings(session_id, sets_root=sets_root, hidden=hidden)
        if not 0 <= pairing_index < len(pairings):
            raise PairingNotFound(
                f"session {session_id!r} has {len(pairings)} pairings; index {pairing_index} is out of range"
            )
        pairing = pairings[pairing_index]
        win_start, win_end, title = pairing.window_start_s, pairing.window_end_s, pairing.label()
    elif start_s is not None and end_s is not None:
        win_start, win_end, title = start_s, end_s, f"Open DJ set {session_id}"
    elif start_s is None and end_s is None:
        win_start, win_end, title = audio_origin, math.inf, f"Open DJ set {session_id}"
    else:
        raise ReplayShareError("give both start_s and end_s, or neither")
    if win_end <= win_start:
        raise ReplayShareError(f"empty window: {win_start} .. {win_end}")

    audio_start = max(0.0, win_start - audio_origin)
    audio_end = win_end - audio_origin
    out_dir.mkdir(parents=True, exist_ok=True)
    mix = out_dir / MIX_FILE
    duration = encode_mix_window(
        segments,
        audio_start,
        audio_end if math.isfinite(audio_end) else 10.0**7,
        mix,
        max_asset_bytes=max_asset_bytes,
    )
    window_origin = audio_origin + audio_start  # set time of mix t=0
    initial, controls = fold_controls(_control_rows(session_id, state), audio_start, audio_start + duration)
    in_window = [p for p in plays if p.end_s > window_origin and p.start_s < window_origin + duration]
    play_rows = [_play_json(p, window_origin) for p in in_window]
    captured = sorted({c["control"] for c in controls} | set(initial))
    doc = {
        "kind": REPLAY_KIND,
        "v": REPLAY_SCHEMA_VERSION,
        "title": title,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "audio": {"file": MIX_FILE, "duration_s": round(duration, 3), "set_offset_s": round(window_origin, 3)},
        "plays": play_rows,
        "initial": initial,
        "controls": controls,
        "captured_controls": captured,
        "waveform": three_band_waveform(_decode_mono(mix), CFG.WAVEFORM_RATE_HZ, CFG.WAVEFORM_HOP_S),
    }
    (out_dir / REPLAY_JSON).write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    return ReplayBundle(out_dir=out_dir, title=title, duration_s=duration, control_count=len(controls), plays=play_rows)


# ---------------------------------------------------------------------------
# public: publish
# ---------------------------------------------------------------------------

_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+$")


def new_share_token() -> str:
    """A lowercase base36-ish token, valid as a Pages branch alias (<= 28 chars)."""
    alphabet = "abcdefghijklmnopqrstuvwxyz0123456789"
    # A leading letter keeps the alias a valid DNS label start.
    return secrets.choice(alphabet[:26]) + "".join(secrets.choice(alphabet) for _ in range(CFG.TOKEN_LEN - 1))


def share_url(token: str, project: str = CFG.PAGES_PROJECT) -> str:
    return f"https://{token}.{project}.pages.dev/sets/watch"


def site_headers() -> str:
    """Cloudflare Pages ``_headers``: framable embed (no frame-busting), short-cached bundle, immutable assets."""
    bundle = "".join(f"/{name}\n  Cache-Control: {CFG.BUNDLE_CACHE}\n" for name in (REPLAY_JSON, TRACKS_JSON, MIX_FILE))
    return (
        "/*\n"
        "  X-Content-Type-Options: nosniff\n"
        "  Referrer-Policy: strict-origin-when-cross-origin\n"
        "/sets/embed*\n"
        "  Content-Security-Policy: frame-ancestors *\n"
        f"{bundle}"
        "/_app/immutable/*\n"
        f"  Cache-Control: {CFG.IMMUTABLE_CACHE}\n"
    )


def api_rewrites(snapshot_dir: Path) -> str:
    """Pages ``_redirects`` 200 rewrites: each frozen ``/api/...`` path answers from ``/_api/...json``."""
    lines = []
    for f in sorted(snapshot_dir.rglob("*.json")):
        rel = f.relative_to(snapshot_dir).with_suffix("").as_posix()
        lines.append(f"/api/{rel} /{API_SITE_DIR}/{rel}.json 200\n")
    return "".join(lines)


def stage_site(bundle_dir: Path, player_dir: Path, site_dir: Path) -> None:
    """Copy the replay player build and the bundle into one static tree."""
    if not (player_dir / "index.html").is_file():
        raise ReplayShareError(
            f"replay player build missing at {player_dir}: run `pnpm build:replay` in apps/webui/frontend "
            "(or set MDT_REPLAY_PLAYER_DIR)"
        )
    shutil.copytree(player_dir, site_dir, dirs_exist_ok=True)
    for name in (REPLAY_JSON, MIX_FILE):
        shutil.copy2(bundle_dir / name, site_dir / name)
    if (bundle_dir / TRACKS_JSON).is_file():
        shutil.copy2(bundle_dir / TRACKS_JSON, site_dir / TRACKS_JSON)
    snapshot = bundle_dir / API_SNAPSHOT_DIR
    if snapshot.is_dir():
        shutil.copytree(snapshot, site_dir / API_SITE_DIR, dirs_exist_ok=True)
        (site_dir / "_redirects").write_text(api_rewrites(snapshot), encoding="utf-8")
    (site_dir / "_headers").write_text(site_headers(), encoding="utf-8")
    # Unlisted share: keep search engines away from the token subdomain.
    (site_dir / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")


def _wrangler_cmd(site_dir: Path, token: str, project: str) -> list[str]:
    deploy = [
        *CFG.WRANGLER,
        "pages",
        "deploy",
        str(site_dir),
        "--project-name",
        project,
        "--branch",
        token,
        "--commit-dirty=true",
    ]
    if os.environ.get("CLOUDFLARE_API_TOKEN"):
        return deploy
    doppler = shutil.which("doppler")
    if doppler is None:
        raise ReplayShareError("CLOUDFLARE_API_TOKEN is not set and the doppler CLI is not installed")
    project_cfg = CFG.DOPPLER_SCOPE.split("/")
    if len(project_cfg) != 2:
        raise ReplayShareError(f"MDT_REPLAY_DOPPLER must be <project>/<config>, got {CFG.DOPPLER_SCOPE!r}")
    return [doppler, "run", "-p", project_cfg[0], "-c", project_cfg[1], "--", *deploy]


def publish_bundle(
    bundle_dir: Path, *, token: str | None = None, player_dir: Path | None = None, project: str = CFG.PAGES_PROJECT
) -> str:
    """Deploy the player + bundle as Pages branch ``token``; return the share URL."""
    token = token or new_share_token()
    if len(token) < CFG.TOKEN_LEN or not _TOKEN_RE.match(token):
        raise ReplayShareError(f"share token must be >= {CFG.TOKEN_LEN} chars of [a-z0-9]")
    with tempfile.TemporaryDirectory(prefix="odj-replay-site-") as tmp:
        site = Path(tmp) / "site"
        stage_site(bundle_dir, player_dir or CFG.PLAYER_DIR, site)
        _run(_wrangler_cmd(site, token, project), "wrangler pages deploy")
    return share_url(token, project)


# ---------------------------------------------------------------------------
# CLI: python -m apps.sets replay-share
# ---------------------------------------------------------------------------


def _cli_hidden(state_db: str | None) -> frozenset[str]:
    from apps.shared.state.phase08_open import default_state_db_path
    from apps.shared.state.tracklist_hidden import hidden_stable_ids_at

    return hidden_stable_ids_at(Path(state_db) if state_db else default_state_db_path())


def _dispatch_cli(args: argparse.Namespace) -> int:
    root = Path(args.sets_root) if args.sets_root else None
    hidden = _cli_hidden(args.state_db)
    if args.list:
        for p in session_pairings(args.session_id, sets_root=root, hidden=hidden):
            print(f"{p.index:3d}  {p.window_start_s:8.1f}-{p.window_end_s:8.1f}s  {p.label()}")
        return 0
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="odj-replay-bundle-"))
    bundle = build_replay_bundle(
        args.session_id,
        out,
        pairing_index=args.pairing,
        start_s=args.start,
        end_s=args.end,
        sets_root=root,
        hidden=hidden,
    )
    print(f"bundle {bundle.out_dir} ({bundle.duration_s:.1f}s, {bundle.control_count} control events): {bundle.title}")
    if args.publish:
        print(publish_bundle(out))
    return 0


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    sp = sub.add_parser("replay-share", help="build (and publish) a hosted replay of a pairing or set")
    sp.add_argument("session_id")
    sp.add_argument("--list", action="store_true", help="list the set's pairings and exit")
    sp.add_argument("--pairing", type=int, default=None, help="pairing index from --list")
    sp.add_argument("--start", type=float, default=None, help="window start, set seconds")
    sp.add_argument("--end", type=float, default=None, help="window end, set seconds")
    sp.add_argument("--out", default=None, help="bundle directory (default: a temp dir)")
    sp.add_argument("--sets-root", default=None)
    sp.add_argument("--state-db", default=None, help="state.db for hidden tracks (default: the app's)")
    sp.add_argument("--publish", action="store_true", help="deploy to Cloudflare Pages and print the link")
    sp.set_defaults(func=_dispatch_cli)


__all__ = [
    "API_SNAPSHOT_DIR",
    "CFG",
    "MIX_FILE",
    "REPLAY_JSON",
    "TRACKS_JSON",
    "Pairing",
    "PairingNotFound",
    "Play",
    "ReplayBundle",
    "ReplayShareError",
    "add_parser",
    "api_rewrites",
    "build_replay_bundle",
    "fold_controls",
    "new_share_token",
    "publish_bundle",
    "session_pairings",
    "session_plays",
    "share_url",
    "site_headers",
    "stage_site",
    "three_band_waveform",
]
