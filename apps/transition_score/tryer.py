"""``try_pair``: propose, render, score and rank candidates for one pair (TRYER-03).

Flow per pair (spec 10 section 3, the render loop):

1. profiles and audio paths for both tracks from a :class:`TrackSource`
   (the running engine's ``/tracks/{id}`` and ``/anlz`` routes, the same
   documents ``opendj dj`` plans from, and ``data_dir``'s state.db for the
   audio file);
2. the injected AutoDJ service for ``n`` plans;
3. the same service compiles each render plan, every candidate
   starting at the same outgoing bar (so switching candidates mid-audition
   keeps the musical position);
4. ``odj-audio render --plan --decks-out`` in a subprocess, one per worker,
   workers capped at cores minus 2, into a temporary directory of its own;
   the WAV headers are checked against the renderer's summary, the float
   WAVs rewritten as 16-bit, read back, and the directory removed;
5. :func:`apps.transition_score.scorer.score_render` on the 16-bit audio;
6. ranked best first (unscored last).

Every request renders fresh: there is no render cache (decision D7, Tue 27 Oct 2026; a cache saved 2.5 to
4.5 s of render per candidate against 5 to 7.5 s of scoring, and drew a review finding every round).
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import math
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote

import httpx
import numpy as np

from apps.autodj.contract import (
    AutoDjService,
    ProfileError,
    RenderLayout,
    RenderPlanError,
    TrackProfile,
    TransitionPlan,
)
from apps.shared import engine_decode
from apps.shared.engine_origin import EngineOrigin, resolve_origin, unreachable
from apps.shared.odj_audio_binary import OdjAudioUnavailable, find_binary
from apps.shared.platform_paths import PROJECT_ROOT
from apps.transition_score.contract import CORE_FACTORS, SCORER_VERSION, Candidate, Measured, TryResult, rank_key
from apps.transition_score.energy import build_energy_block
from apps.transition_score.render_artifacts import (
    KEPT_RENDER_PLAN,
    RENDER_BATCH_JSON,
    write_render_batch,
)

if TYPE_CHECKING:
    from apps.transition_score.scorer import RenderContext

#: The extra that carries the try-er's audio stack (soundfile, scipy).
AUDIO_EXTRA = "analysis"


def _audio_stack() -> ModuleType:
    """soundfile, imported when a try needs it, with scipy checked beside it.

    Imported here, not at module top: the engine imports the try route at
    startup, and an install without the ``analysis`` extra must still start
    and answer a try with this error instead of failing to boot.
    """
    try:
        import scipy.signal  # noqa: F401  (the scorer's DSP; checked here so the error names the extra)
        import soundfile
    except ModuleNotFoundError as error:
        raise TryError(
            f"the try-er needs the '{AUDIO_EXTRA}' extra ({error.name} is not installed): uv sync --extra {AUDIO_EXTRA}"
        ) from error
    return soundfile


#: Each candidate renders into its own temporary directory with this prefix, removed when it is scored.
RENDER_TMP_PREFIX = "odj-try-"
#: A render longer than this is stuck, not slow (a 40 s window renders in about a second).
RENDER_TIMEOUT_S = 120.0
#: Cores left for the live engine and the page.
RESERVED_CORES = 2
OUT_DECK, IN_DECK = 1, 2
#: Deck starts and stops are seams: a deck entering mid-waveform clicks unless it ramps.
#: (A TransitionPlan has no loop control yet; a loop wrap becomes a seam here when it gets one.)
_TRANSPORT_ACTIONS = frozenset({"play", "stop"})
_LEVEL_CONTROLS = frozenset({"fader", "trim", "eq_low", "eq_mid", "eq_high", "filter"})


_log = logging.getLogger(__name__)


class TryError(RuntimeError):
    """The pair cannot be tried (no proposals, a render that failed)."""


class PairNotTryable(TryError):
    """THIS pair cannot be tried (a track without audio or usable analysis, no proposal, nothing renderable), as
    opposed to a renderer or infrastructure failure, which would hit every pair: a batch may skip only this."""


class AudioUnavailable(PairNotTryable):
    """A track's audio file is not on this machine; the message names the track only, never a server path."""

    def __init__(self, stable_id: str) -> None:
        super().__init__(f"track {stable_id} has no audio on this server: relink or re-import it")
        self.stable_id = stable_id


class TrackSource(Protocol):
    """Where a track's profile and audio come from."""

    def profile(self, stable_id: str) -> TrackProfile: ...

    def audio_path(self, stable_id: str) -> Path: ...


#: Profile resolution, the same as ``opendj dj`` reads (apps.opendj_cli.dj_service.PROFILE_POINTS).
PROFILE_POINTS = 2048
HTTP_TIMEOUT_S = 30.0


class ProfileReader(Protocol):
    def profile(self, stable_id: str) -> TrackProfile: ...


class EngineProfiles:
    """Track profiles from a running engine's HTTP API: the track and anlz payloads ``opendj dj`` reads.

    Lives here, not as a call into apps.opendj_cli, because the CLI layer sits above this domain
    package (import-linter ``webui-is-the-top-layer``); both build the profile through
    :class:`apps.autodj.contract.AutoDjService`.
    """

    def __init__(
        self, origin: EngineOrigin, autodj: AutoDjService, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.origin = origin
        self._autodj = autodj
        self._transport = transport
        self._profiles: dict[str, TrackProfile] = {}

    def _get(self, path: str) -> Any:
        try:
            # trust_env=False: the origin names this engine's own address, so an
            # HTTP(S)_PROXY / ALL_PROXY in the environment must never carry the
            # read elsewhere (a refusing proxy would read as a failed fetch).
            with httpx.Client(timeout=HTTP_TIMEOUT_S, transport=self._transport, trust_env=False) as client:
                response = client.get(f"{self.origin.base_url}{path}")
        except httpx.TransportError as error:
            raise unreachable(self.origin, error) from error
        if response.status_code == 404:
            raise PairNotTryable(f"GET {path} -> 404: {response.text[:300]}")
        if not response.is_success:
            raise TryError(f"GET {path} -> {response.status_code}: {response.text[:300]}")
        return response.json()

    def profile(self, stable_id: str) -> TrackProfile:
        if stable_id not in self._profiles:
            quoted = quote(stable_id, safe="")
            track = self._get(f"/api/v1/tracks/{quoted}")
            anlz = self._get(f"/api/v1/tracks/{quoted}/anlz?points={PROFILE_POINTS}")
            try:
                self._profiles[stable_id] = self._autodj.profile_from_payloads(anlz, track)
            except ProfileError as error:
                raise PairNotTryable(f"{stable_id}: no usable analysis: {error}") from error
        return self._profiles[stable_id]


@dataclass
class EngineTrackSource:
    """Profiles from the running engine (as ``opendj dj`` reads them), audio from ``data_dir``'s state.db."""

    data_dir: Path
    autodj: AutoDjService

    def __post_init__(self) -> None:
        self._service: ProfileReader = EngineProfiles(resolve_origin(), self.autodj)

    def profile(self, stable_id: str) -> TrackProfile:
        return self._service.profile(stable_id)

    def audio_path(self, stable_id: str) -> Path:
        from apps.stems.cli import resolve_audio_path

        try:
            return resolve_audio_path(self.data_dir, stable_id)
        except FileNotFoundError as error:
            _log.warning("try-er: no audio for %s: %s", stable_id, error)
            raise AudioUnavailable(stable_id) from error


# ----- rendering -----------------------------------------------------------------


def odj_audio_binary() -> Path:
    """The renderer: ``ODJ_AUDIO_BIN``, else the newest cargo build in this checkout."""
    try:
        return find_binary(os.environ, PROJECT_ROOT).path
    except OdjAudioUnavailable as error:
        raise TryError(str(error)) from error


def worker_count(jobs: int) -> int:
    return max(1, min(jobs, (os.cpu_count() or 1) - RESERVED_CORES))


@dataclass(frozen=True)
class Render:
    """One render on disk for the length of one request: 16-bit mix and decks, the renderer's summary, its wall time."""

    directory: Path
    summary: dict[str, Any]
    render_ms: float

    @property
    def mix_path(self) -> Path:
        return self.directory / "mix.wav"

    def deck_path(self, deck: int) -> Path:
        return self.directory / "decks" / f"deck{deck}.wav"


#: Peak a 16-bit render is scaled to when the float render goes past full scale.
PCM16_CEILING = 0.999


def write_pcm16_set(paths: list[Path]) -> float:
    """Rewrite float WAVs as 16-bit in place, ALL by one gain, and return that gain in dB.

    A render that goes past full scale is scaled down (never clipped) so the
    clipping it would cause is still measurable: the reader divides the gain
    back out (:func:`read_render`). The same gain on the mix and every deck
    keeps their levels comparable.
    """
    sf = _audio_stack()
    audio = [sf.read(p, dtype="float32", always_2d=True) for p in paths]
    peak = max(float(np.abs(a).max(initial=0.0)) for a, _ in audio)
    if not math.isfinite(peak):
        raise TryError(f"the render holds non-finite samples (peak {peak}): refused, never scored")
    gain = min(1.0, PCM16_CEILING / peak) if peak > 0 else 1.0
    for path, (samples, sr) in zip(paths, audio, strict=True):
        temporary = path.with_suffix(".pcm16.wav")
        sf.write(temporary, samples * gain, sr, subtype="PCM_16")
        temporary.replace(path)
    return 20.0 * math.log10(gain)


def _field(summary: Mapping[str, Any], key: str, kind: type, where: str = "render summary") -> Any:
    """One renderer summary field, present and of its type, or TryError naming it: never a default."""
    if key not in summary:
        raise TryError(f"{where} has no {key!r}: the renderer's summary contract changed")
    value = summary[key]
    if kind is float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    elif kind is int:
        ok = isinstance(value, int) and not isinstance(value, bool)
    else:
        ok = isinstance(value, kind)
    if not ok:
        raise TryError(f"{where} {key!r} is {value!r}, not a {kind.__name__}")
    return value


@dataclass(frozen=True)
class RenderTelemetry:
    """Every renderer summary field the scorer reads, checked once."""

    sample_rate: int
    duration_s: float
    master_tempo: bool
    #: (deck, tempo ratio) for every tempo point the renderer reported.
    tempo: tuple[tuple[int, float], ...]
    pcm16_gain_db: float


def parse_telemetry(summary: Mapping[str, Any], decks: tuple[int, int]) -> RenderTelemetry:
    """The summary fields the scorer depends on, or TryError naming the first that is missing or mistyped.

    Every deck the plan loads must report at least one tempo point (the renderer
    reports one at load): without them the stretch and key-shift vetoes would
    have nothing to read, and a stand-in ratio would pass them unmeasured.
    """
    sample_rate = _field(summary, "sample_rate", int)
    if sample_rate <= 0:
        raise TryError(f"render summary sample_rate is {sample_rate}")
    points: list[tuple[int, float]] = []
    for index, point in enumerate(_field(summary, "tempo", list)):
        where = f"render summary tempo[{index}]"
        if not isinstance(point, Mapping):
            raise TryError(f"{where} is not an object")
        ratio = _field(point, "tempo", float, where)
        if ratio <= 0:
            raise TryError(f"{where} tempo is {ratio}")
        points.append((_field(point, "deck", int, where), float(ratio)))
    missing = [deck for deck in decks if deck not in {d for d, _ in points}]
    if missing:
        raise TryError(
            f"render summary has no tempo telemetry for deck(s) {missing}: stretch and key shift cannot be measured"
        )
    return RenderTelemetry(
        sample_rate=sample_rate,
        # From the frame count the WAV headers were checked against, never a separately reported duration.
        duration_s=_field(summary, "frames", int) / sample_rate,
        master_tempo=_field(summary, "master_tempo", bool),
        tempo=tuple(points),
        pcm16_gain_db=float(_field(summary, "pcm16_gain_db", float)),
    )


def read_render(path: Path, summary: Mapping[str, Any]) -> np.ndarray:
    """A 16-bit render back at its float level (the PCM16 gain divided out)."""
    gain_db = float(_field(summary, "pcm16_gain_db", float))
    audio = _audio_stack().read(path, dtype="float32", always_2d=True)[0]
    return audio / np.float32(10.0 ** (gain_db / 20.0))


def _run_renderer(engine: Path, plan_path: Path, work: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            str(engine),
            "render",
            "--plan",
            str(plan_path),
            "--out",
            str(work / "mix.wav"),
            "--decks-out",
            str(work / "decks"),
        ],
        capture_output=True,
        text=True,
        timeout=RENDER_TIMEOUT_S,
        check=False,
    )


@contextmanager
def _refused_on_bad_renderer_output() -> Iterator[None]:
    """A missing or unreadable file the renderer was meant to write is a refusal of this candidate (TryError),
    not an error that sinks the try. Only file and audio-decoding errors are converted."""
    sf = _audio_stack()
    try:
        yield
    except (OSError, sf.SoundFileError) as error:
        raise TryError(f"renderer output missing or unreadable: {error}") from error


def _render_into(work: Path, text: str, sha: str, engine: Path) -> tuple[dict[str, Any], float]:
    """Run the renderer on ``text`` inside ``work``; the summary and the wall time, or TryError naming why not."""
    plan_path = work / "plan.json"
    plan_path.write_text(text, encoding="utf-8", newline="\n")
    started = time.perf_counter()
    try:
        completed = _run_renderer(engine, plan_path, work)
    except subprocess.TimeoutExpired as error:
        raise TryError(f"odj-audio render passed its {RENDER_TIMEOUT_S:g} s deadline: refused") from error
    except OSError as error:
        raise TryError(f"odj-audio could not start ({engine}): {error}") from error
    render_ms = (time.perf_counter() - started) * 1000.0
    if completed.returncode != 0:
        raise TryError(f"odj-audio render failed ({completed.returncode}): {completed.stderr.strip()[:500]}")
    lines = completed.stdout.strip().splitlines()
    try:
        summary = json.loads(lines[-1]) if lines else None
    except json.JSONDecodeError:
        summary = None
    if not isinstance(summary, dict):
        raise TryError(f"the renderer exited 0 without a JSON summary line: {completed.stdout[-300:]!r}")
    if _field(summary, "plan_sha256", str) != sha:
        raise TryError(f"renderer read a different plan: {summary['plan_sha256']} != {sha}")
    return summary, render_ms


def check_wav_headers(paths: list[Path], summary: Mapping[str, Any]) -> None:
    """Each output's header must match the renderer's summary: its ``sample_rate``, ``channels`` and ``frames``
    (``channels`` is the writer's own count, ``wav.rs`` ``STEREO_CHANNELS``). A mismatch, or a summary without
    one of them, is TryError naming the file and field, so that candidate is refused."""
    sf = _audio_stack()
    infos = [(path, sf.info(path)) for path in paths]  # an unreadable file is the first thing to name
    expected = {
        "sample rate": _field(summary, "sample_rate", int),
        "channels": _field(summary, "channels", int),
        "frames": _field(summary, "frames", int),
    }
    for path, info in infos:
        found = {"sample rate": info.samplerate, "channels": info.channels, "frames": info.frames}
        for name, value in expected.items():
            if found[name] != value:
                raise TryError(f"{path.name}: WAV {name} is {found[name]}, the render summary says {value}")


def render_plan_json(document: Mapping[str, Any], directory: Path, binary: Path | None = None) -> Render:
    """Render a ``plan.rs`` document into ``directory`` (created here, and the caller's to remove).

    The renderer's float WAVs are checked against its summary, then rewritten as 16-bit by one gain.
    Anything the renderer can get wrong for this document is TryError: the caller refuses the candidate.
    """
    engine = binary or odj_audio_binary()
    text = json.dumps(document, sort_keys=True, separators=(",", ":"))
    directory.mkdir(parents=True)
    summary, render_ms = _render_into(directory, text, hashlib.sha256(text.encode()).hexdigest(), engine)
    with _refused_on_bad_renderer_output():
        decks = sorted((directory / "decks").glob("deck*.wav"))
        if not decks:
            raise TryError("the renderer wrote no deck outputs: --decks-out wrote nothing")
        outputs = [directory / "mix.wav", *decks]
        check_wav_headers(outputs, summary)
        summary["pcm16_gain_db"] = write_pcm16_set(outputs)
    return Render(directory, summary, render_ms)


# ----- scoring a render ------------------------------------------------------------


def _render_s(plan_bar: float, plan: TransitionPlan, out_profile: TrackProfile, layout: RenderLayout) -> float:
    return (out_profile.time_of_bar(plan.out.start_bar + plan_bar) - layout.start_out_s) / layout.out_ratio


def rendered_steps(
    plan: TransitionPlan, out_profile: TrackProfile, layout: RenderLayout, *, autodj: AutoDjService
) -> tuple[tuple[Any, ...], tuple[float, ...]]:
    """(level steps, transport seams) at the times the render applied them, after render time zero.

    Each event is timed at its ``effective_bars`` bar, the one ``compile_render_plan`` renders it at (a play at its
    quantized launch). An event the render applies at time zero (context start or a hoisted incoming set,
    ``renders_at_start``) is not a step in the overlap, so it is not scored at its nominal bar."""
    from apps.transition_score.scorer import Step

    bars = autodj.effective_bars(plan)
    kept = {
        id(event) for deck in (plan.out.deck, plan.in_.deck) for event in autodj.surviving_transport(plan.events, deck)
    }
    timed = [
        (
            event,
            0.0 if autodj.renders_at_start(event, plan, layout) else _render_s(bars[index], plan, out_profile, layout),
        )
        for index, event in enumerate(plan.events)
        if not (_is_transport_seam(event) and id(event) not in kept)
    ]
    after_zero = [(e, at) for e, at in timed if at > 0]
    steps = tuple(Step(at, "out" if e.deck == plan.out.deck else "in") for e, at in after_zero if _is_level_step(e))
    seams = tuple(at for e, at in after_zero if _is_transport_seam(e))
    return steps, seams


def _is_level_step(event: Any) -> bool:
    return event.kind == "set" and event.name in _LEVEL_CONTROLS and event.deck is not None


def _is_transport_seam(event: Any) -> bool:
    return event.kind == "do" and event.name in _TRANSPORT_ACTIONS


def render_context(
    plan: TransitionPlan,
    out_profile: TrackProfile,
    layout: RenderLayout,
    summary: Mapping[str, Any],
    *,
    autodj: AutoDjService,
) -> RenderContext:
    """What the plan meant, on the render's clock, for the scorer."""
    from apps.transition_score.scorer import RenderContext

    telemetry = parse_telemetry(summary, (plan.out.deck, plan.in_.deck))
    out_tempos = {round(ratio, 9) for deck, ratio in telemetry.tempo if deck == plan.out.deck}
    allowed_out = {1.0, round(layout.out_ratio, 9)}
    if out_tempos - allowed_out:
        raise TryError(
            f"the outgoing deck's tempo moves in this plan ({sorted(out_tempos)}); its grid on the render clock is not mapped yet"
        )

    steps, seams = rendered_steps(plan, out_profile, layout, autodj=autodj)
    return RenderContext(
        seams_s=seams,
        sample_rate=telemetry.sample_rate,
        beat_s=layout.out_bar_s / 4.0,
        overlap_s=(_render_s(0.0, plan, out_profile, layout), _render_s(float(plan.bars), plan, out_profile, layout)),
        out_downbeats_s=tuple(layout.out_downbeats_render_s(out_profile, telemetry.duration_s)),
        steps=steps,
        tempo_ratios=tuple(ratio for _, ratio in telemetry.tempo),
        pitch_follows_tempo=not telemetry.master_tempo,
        # Round 14: the scorer skips its loudness-loss veto only for an explicit wind-down plan; free text is read as
        # the proposer reads it, and a plan with no intent stays None (never assumed to be one).
        intent=None if plan.intent is None else autodj.parse_intent(plan.intent),
        # D13: lull_then_drop asks for the outgoing's lull. First-class on TransitionPlan; extra cannot override.
        shape=plan.to_document().get("shape"),
        bass_hit_s=_bass_hit_s(plan, out_profile, layout),
        out_phrase_starts_s=tuple(
            _render_s(float(section.start_bar - plan.out.start_bar), plan, out_profile, layout)
            for section in out_profile.sections
        ),
    )


def _bass_hit_s(plan: TransitionPlan, out_profile: TrackProfile, layout: RenderLayout) -> float | None:
    """The plan's incoming bass hit on the render clock (#7818 D11 ``bass_entry.hit_plan_bar``), or None without one."""
    # D11: incoming bass hit on the render clock (`bass_entry.hit_plan_bar`), or None without one.
    entry = plan.to_document().get("bass_entry")
    if not isinstance(entry, Mapping) or entry.get("hit_plan_bar") is None:
        return None
    return _render_s(float(entry["hit_plan_bar"]), plan, out_profile, layout)


def content_bass_entry_bar(profile: TrackProfile) -> int | None:
    """The track's own bass entry (1-based bar): the first bar whose bar_bass holds at 0.8 x its p90 for 4 bars."""
    if not profile.bar_bass:
        return None
    bass = np.asarray(profile.bar_bass)
    loud = bass >= 0.8 * float(np.percentile(bass, 90))
    return next((i + 1 for i in range(len(loud) - 3) if loud[i : i + 4].all()), None)


def incoming_on_render_clock(
    plan: TransitionPlan,
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    layout: RenderLayout,
    in_audio: Path,
    frames: int,
    sample_rate: int = 48000,
    *,
    autodj: AutoDjService,
) -> tuple[float | None, np.ndarray]:
    """(the incoming's content bass entry on the render clock or None, its source audio placed at its play and
    tempo-matched to the render) for round 15's early_handover and low_hole. The source cut is always the cued
    ``plan.in_.start_bar`` (the same seek ``compile_render_plan`` and live ``compile_plan`` apply at time zero);
    ``play_s`` is where that paused cue begins on the render clock."""
    from scipy.signal import resample_poly

    bars = autodj.effective_bars(plan)
    play_bar = next(
        bars[i] for i, e in enumerate(plan.events) if e.kind == "do" and e.name == "play" and e.deck == plan.in_.deck
    )
    play_s = _render_s(play_bar, plan, out_profile, layout)
    in_start = in_profile.time_of_bar(plan.in_.start_bar)
    entry = content_bass_entry_bar(in_profile)
    entry_s = None if entry is None else play_s + (in_profile.time_of_bar(entry) - in_start) / layout.in_ratio
    need = int((frames / sample_rate - play_s) * layout.in_ratio * sample_rate) + sample_rate
    source = outgoing_natural(in_audio, in_start, max(need, 1), sample_rate)
    stretched = resample_poly(source, 10000, round(10000 * layout.in_ratio), axis=0).astype(np.float32)
    placed = np.zeros((frames, source.shape[1]), dtype=np.float32)
    start = max(0, round(play_s * sample_rate))
    count = max(0, min(len(stretched), frames - start))
    placed[start : start + count] = stretched[:count]
    return entry_s, placed


def outgoing_natural(path: Path, start_s: float, frames: int, sample_rate: int, out_ratio: float = 1.0) -> np.ndarray:
    """The outgoing track's own audio from ``start_s`` for ``frames`` at ``sample_rate`` (round 14): what it would be
    playing alone, the level the scorer holds the mix to. A constant heard load ratio resamples like the incoming
    deck; past the file's end it is silence."""
    from math import gcd

    from scipy.signal import resample_poly

    soundfile = _audio_stack()
    with soundfile.SoundFile(str(path)) as source:
        rate = source.samplerate
        need_source = math.ceil(frames * rate / sample_rate * out_ratio) + 64
        source.seek(min(source.frames, round(start_s * rate)))
        audio = source.read(need_source, dtype="float32", always_2d=True)
    if rate != sample_rate:
        common = gcd(rate, sample_rate)
        audio = resample_poly(audio, sample_rate // common, rate // common, axis=0).astype(np.float32)
    if not math.isclose(out_ratio, 1.0, rel_tol=0.0, abs_tol=1e-12):
        audio = resample_poly(audio, 10000, round(10000 * out_ratio), axis=0).astype(np.float32)
    if len(audio) < frames:
        audio = np.concatenate([audio, np.zeros((frames - len(audio), audio.shape[1]), dtype=np.float32)])
    return audio[:frames]


@dataclass(frozen=True)
class _Job:
    """What every candidate of one try shares."""

    autodj: AutoDjService
    out_profile: TrackProfile
    in_profile: TrackProfile
    audio: tuple[Path, Path]
    context_bars: int
    start_out_bar: float
    binary: Path
    #: What the scorer reads each track's own audio from: the source when it is PCM, else the engine's decode of it.
    natural: tuple[Path, Path]
    #: Where the caller keeps each candidate's 16-bit mix and deck WAVs (``<dir>/<cid>/``); None keeps nothing.
    keep_renders_in: Path | None = None


def _keep_render(render: Render, cid: str, job: _Job) -> Path | None:
    """Copy this candidate's 16-bit mix and deck WAVs to ``<keep_renders_in>/<cid>/`` before the temporary directory
    goes; the kept mix, or None when the caller keeps nothing. The folder must not exist: nothing is overwritten."""
    if job.keep_renders_in is None:
        return None
    target = job.keep_renders_in / cid
    target.mkdir()  # FileExistsError if it is there: never overwritten
    sources = _kept_render_sources(render)
    try:
        (target / "decks").mkdir()
        for source in sources:
            relative = source.relative_to(render.directory)
            with source.open("rb") as reader, (target / relative).open("xb") as writer:
                shutil.copyfileobj(reader, writer)
    except BaseException:
        shutil.rmtree(target)  # a partial copy never outlives its failure
        raise
    return target / "mix.wav"


def _kept_render_sources(render: Render) -> list[Path]:
    """Return the render files that must survive scoring for lane drawing."""
    sources = [render.mix_path, *sorted((render.directory / "decks").glob("deck*.wav"))]
    plan_json = render.directory / KEPT_RENDER_PLAN
    if not plan_json.is_file():
        raise TryError(f"renderer did not leave {KEPT_RENDER_PLAN}")
    sources.append(plan_json)
    return sources


def _planner_rows_by_sha(proposed: Mapping[str, Any], autodj: AutoDjService) -> dict[str, dict[str, Any]]:
    by_sha: dict[str, dict[str, Any]] = {}
    for row in proposed.get("proposals") or []:
        plan = autodj.parse_plan(row["plan"])
        _, sha = _recorded_plan(plan)
        by_sha[sha] = row
    return by_sha


def _attach_planner_confidence(
    candidates: tuple[Candidate, ...],
    proposed: Mapping[str, Any],
    autodj: AutoDjService,
) -> tuple[Candidate, ...]:
    by_sha = _planner_rows_by_sha(proposed, autodj)
    if not by_sha:
        return candidates
    enriched: list[Candidate] = []
    for candidate in candidates:
        row = by_sha.get(candidate.plan_sha256)
        if row is None:
            enriched.append(candidate)
            continue
        enriched.append(
            dataclasses.replace(
                candidate,
                planner_confidence=row.get("confidence"),
                planner_weakest_factor=row.get("weakest_factor"),
                planner_confidence_title=row.get("confidence_title"),
            )
        )
    return tuple(enriched)


def _recorded_plan(plan: TransitionPlan) -> tuple[dict[str, Any], str]:
    """The plan JSON a Candidate stores, and the sha256 of its canonical bytes.

    Typed fields plus extra, typed winning (``TransitionPlan.to_document``): the same
    document ``render_context`` reads, so calibration rescore rebuilds shape and bass_entry.
    """
    document = plan.to_document()
    digest = hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
    return document, digest


def _candidate(index: int, plan: TransitionPlan, job: _Job) -> Candidate:
    out_profile, in_profile, audio = job.out_profile, job.in_profile, job.audio
    context_bars, start_out_bar = job.context_bars, job.start_out_bar
    document = job.autodj.compile_render_plan(
        plan, out_profile, in_profile, context_bars, out_audio=audio[0], in_audio=audio[1], start_out_bar=start_out_bar
    )
    layout = job.autodj.layout_of(plan, out_profile, in_profile, context_bars, start_out_bar=start_out_bar)
    with tempfile.TemporaryDirectory(prefix=RENDER_TMP_PREFIX) as scratch:
        render = render_plan_json(document, Path(scratch) / "render", job.binary)
        with _refused_on_bad_renderer_output():
            mix = read_render(render.mix_path, render.summary)
            out_deck = read_render(render.deck_path(plan.out.deck), render.summary)
            in_deck = read_render(render.deck_path(plan.in_.deck), render.summary)
        from apps.transition_score.scorer import score_render

        context = render_context(plan, out_profile, layout, render.summary, autodj=job.autodj)
        natural = outgoing_natural(job.natural[0], layout.start_out_s, len(mix), context.sample_rate, layout.out_ratio)
        in_entry, in_natural = incoming_on_render_clock(
            plan, out_profile, in_profile, layout, job.natural[1], len(mix), autodj=job.autodj
        )
        context = dataclasses.replace(context, out_natural=natural, in_bass_entry_s=in_entry, in_natural=in_natural)
        started = time.perf_counter()  # the scorer alone: no WAV reads, no keep copy, no temp cleanup
        result = score_render(mix, out_deck, in_deck, context)
        score_ms = round((time.perf_counter() - started) * 1000.0, 1)
        # Kept only once validated and scored: a refusal before this point leaves no folder behind.
        kept = _keep_render(render, f"c{index + 1}", job)
    recorded, plan_sha256 = _recorded_plan(plan)
    parsed_intent = None if plan.intent is None else job.autodj.parse_intent(plan.intent)
    energy = build_energy_block(plan, out_profile, in_profile, intent=parsed_intent).to_json()
    return Candidate(
        id=f"c{index + 1}",
        plan_json=json.dumps(recorded),
        energy_json=json.dumps(energy),
        plan_sha256=plan_sha256,
        style=plan.style,
        bars=plan.bars,
        metrics_json=json.dumps(
            {**result.metrics, "in_trim_db": plan.in_.trim_db, "in_trim_reason": plan.in_.trim_reason}
        ),
        factors_json=result.factors_json,
        vetoes=result.vetoes,
        measured=result.measured,
        unknown_json=result.unknown_json,
        score=result.score,
        scorer_version=SCORER_VERSION,
        render_ms=round(render.render_ms, 1),
        score_ms=score_ms,
        render_path=None if kept is None else str(kept),
    )


def _candidate_or_refusal(index: int, plan: TransitionPlan, job: _Job) -> Candidate:
    """The scored candidate, or, when its render or layout is refused, the same candidate marked refused with
    the reason. Only refusals are caught (TryError, RenderPlanError); any other error is a defect and propagates."""
    try:
        return _candidate(index, plan, job)
    except (TryError, RenderPlanError) as error:
        return _refused_candidate(index, plan, job.out_profile, job.in_profile, job.autodj, error)


def _refused_candidate(
    index: int,
    plan: TransitionPlan,
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    autodj: AutoDjService,
    error: Exception,
) -> Candidate:
    recorded, plan_sha256 = _recorded_plan(plan)
    parsed_intent = None if plan.intent is None else autodj.parse_intent(plan.intent)
    energy = build_energy_block(plan, out_profile, in_profile, intent=parsed_intent).to_json()
    return Candidate(
        id=f"c{index + 1}",
        plan_json=json.dumps(recorded),
        energy_json=json.dumps(energy),
        plan_sha256=plan_sha256,
        style=plan.style,
        bars=plan.bars,
        metrics_json="{}",
        factors_json="{}",
        vetoes=(),
        measured=Measured(k=0, n=len(CORE_FACTORS)),
        unknown_json=json.dumps({"render": f"refused: {error}"}),
        score=None,
        scorer_version=SCORER_VERSION,
        render_ms=None,
        score_ms=0.0,
        refused=str(error),
    )


def _real_audio_paths(audio: tuple[Path, Path], stable_ids: tuple[str, str]) -> tuple[Path, Path]:
    """Each track as the real absolute file it names, so the renderer decodes the same file whatever the caller's
    working directory or symlinks. A missing file is AudioUnavailable naming the track, never the server path."""
    resolved: list[Path] = []
    for path, stable_id in zip(audio, stable_ids, strict=True):
        try:
            resolved.append(path.resolve(strict=True))
        except FileNotFoundError as error:
            _log.warning("try-er: audio for %s is gone from %s", stable_id, path)  # the path stays in the log
            raise AudioUnavailable(stable_id) from error
    return resolved[0], resolved[1]


#: Containers the scorer reads with libsndfile in this process. Anything else (MP3, AAC, FLAC) is decoded once per
#: try, out of process, by the renderer binary: a native decoder fault inside the engine process stops the engine and
#: every deck with it, where a fault in the decoder process is an error on one pair.
PCM_SUFFIXES = frozenset({".wav", ".wave", ".aif", ".aiff"})


@contextmanager
def pcm_sources(audio: tuple[Path, Path], stable_ids: tuple[str, str], binary: Path) -> Iterator[tuple[Path, Path]]:
    """Each track as a file the scorer may open in process: a PCM source as it is, any other as the engine's WAV
    decode, removed when the try ends. A track the engine cannot decode is PairNotTryable naming the track only."""
    if all(path.suffix.lower() in PCM_SUFFIXES for path in audio):
        yield audio
        return
    with tempfile.TemporaryDirectory(prefix=RENDER_TMP_PREFIX + "src-") as folder:
        decoded: list[Path] = []
        for index, (path, stable_id) in enumerate(zip(audio, stable_ids, strict=True)):
            if path.suffix.lower() in PCM_SUFFIXES:
                decoded.append(path)
                continue
            try:
                decoded.append(engine_decode.decode_to_wav(path, Path(folder) / f"source{index}.wav", exe=binary))
            except engine_decode.EngineDecodeFailed as error:
                _log.warning("try-er: %s could not be decoded: %s", stable_id, error)  # the path stays in the log
                raise PairNotTryable(f"track {stable_id} could not be decoded by the audio engine") from error
            except engine_decode.EngineDecoderUnavailable as error:
                raise TryError(str(error)) from error
        yield decoded[0], decoded[1]


def scored_tempo_mode(plan: TransitionPlan) -> TransitionPlan:
    """The plan the scorer renders: a ``glide_to_in`` plan (#14071) as its ``sync_to_out`` form, else unchanged.

    A glide moves the outgoing deck's tempo after the handover, and the render clock maps only a constant outgoing
    tempo (``render_context``). Until that mapping exists (#15001), glide plans are scored as synced plans: the score
    is for the synced version of the transition, not the glide the app plays."""
    if plan.tempo_mode != "glide_to_in":
        return plan
    return dataclasses.replace(plan, tempo_mode="sync_to_out", tempo_over_bars=None)


def _render_attempt(active: list[tuple[int, TransitionPlan]], job: _Job) -> list[Candidate]:
    with ThreadPoolExecutor(max_workers=worker_count(len(active))) as pool:
        futures = [pool.submit(_candidate_or_refusal, index, plan, job) for index, plan in active]
        return [future.result() for future in futures]


def _copy_kept_candidates(candidates_by_index: dict[int, Candidate], keep_renders_in: Path) -> dict[str, str]:
    """Publish staged candidate directories and return their copied document digests."""
    created: list[Path] = []
    digests: dict[str, str] = {}
    try:
        for index, candidate in candidates_by_index.items():
            if candidate.refused is not None:
                continue
            source_mix = Path(candidate.render_path or "")
            source = source_mix.parent
            target = keep_renders_in / candidate.id
            target.mkdir()
            created.append(target)
            for source_file in sorted(source.rglob("*")):
                if not source_file.is_file():
                    continue
                relative = source_file.relative_to(source)
                destination = target / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                with source_file.open("rb") as reader, destination.open("xb") as writer:
                    shutil.copyfileobj(reader, writer)
            plan = _required_kept_plan(target)
            digests[candidate.id] = hashlib.sha256(plan.read_bytes()).hexdigest()
            candidates_by_index[index] = dataclasses.replace(candidate, render_path=str(target / "mix.wav"))
    except BaseException:
        for target in reversed(created):
            shutil.rmtree(target, ignore_errors=True)
        raise
    return digests


def _required_kept_plan(target: Path) -> Path:
    plan = target / KEPT_RENDER_PLAN
    if not plan.is_file():
        raise TryError(f"renderer did not leave {KEPT_RENDER_PLAN}")
    return plan


def _preflight_plans(
    plans: list[TransitionPlan],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    audio: tuple[Path, Path],
    context_bars: int,
    autodj: AutoDjService,
) -> tuple[list[tuple[int, TransitionPlan]], dict[int, Candidate]]:
    active: list[tuple[int, TransitionPlan]] = []
    refusals: dict[int, Candidate] = {}
    for index, plan in enumerate(plans):
        try:
            autodj.layout_of(plan, out_profile, in_profile, context_bars)
            autodj.compile_render_plan(
                plan,
                out_profile,
                in_profile,
                context_bars,
                out_audio=audio[0],
                in_audio=audio[1],
            )
        except RenderPlanError as error:
            refusals[index] = _refused_candidate(index, plan, out_profile, in_profile, autodj, error)
            continue
        active.append((index, plan))
    return active, refusals


def _render_final_candidates(  # noqa: PLR0913 - internal batch state mirrors the public render operation
    plans: list[TransitionPlan],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    audio: tuple[Path, Path],
    natural: tuple[Path, Path],
    *,
    context_bars: int,
    engine: Path,
    keep_renders_in: Path | None,
    autodj: AutoDjService,
) -> tuple[Candidate, ...]:
    active, refusals = _preflight_plans(plans, out_profile, in_profile, audio, context_bars, autodj)
    if not active:
        reasons = "; ".join(f"{candidate.id}: {candidate.refused}" for candidate in refusals.values())
        raise TryError(f"every candidate was refused: {reasons}")
    start = shared_start_out_bar([plan for _, plan in active], out_profile, in_profile, context_bars, autodj=autodj)
    with tempfile.TemporaryDirectory(prefix=RENDER_TMP_PREFIX + "kept-") as staging:
        final_active: list[Candidate] = []
        while active:
            stage = Path(staging) / "attempt"
            if stage.exists():
                shutil.rmtree(stage)
            stage.mkdir()
            job = _Job(
                autodj,
                out_profile,
                in_profile,
                audio,
                context_bars,
                start,
                engine,
                natural,
                stage if keep_renders_in is not None else None,
            )
            attempt = _render_attempt(active, job)
            successful = [pair for pair, candidate in zip(active, attempt, strict=True) if candidate.refused is None]
            refusals.update(
                {index: candidate for (index, _), candidate in zip(active, attempt, strict=True) if candidate.refused}
            )
            if not successful:
                reasons = "; ".join(f"{candidate.id}: {candidate.refused}" for candidate in refusals.values())
                raise TryError(f"every candidate was refused: {reasons}")
            next_start = shared_start_out_bar(
                [plan for _, plan in successful], out_profile, in_profile, context_bars, autodj=autodj
            )
            if math.isclose(next_start, start, rel_tol=0.0, abs_tol=1e-9):
                final_active = attempt
                break
            start, active = next_start, successful
        candidates_by_index = {index: candidate for (index, _), candidate in zip(active, final_active, strict=True)}
        candidates_by_index.update(refusals)
        if keep_renders_in is not None:
            keep_renders_in.mkdir(parents=True, exist_ok=True)
            published = [candidate.id for candidate in candidates_by_index.values() if candidate.refused is None]
            try:
                digests = _copy_kept_candidates(candidates_by_index, keep_renders_in)
                entries = {
                    candidate.id: {
                        "out_deck": plans[index].out.deck,
                        "in_deck": plans[index].in_.deck,
                        "layout": dataclasses.asdict(
                            autodj.layout_of(plans[index], out_profile, in_profile, context_bars, start_out_bar=start)
                        ),
                        "plan_sha256": digests[candidate.id],
                    }
                    for index, candidate in candidates_by_index.items()
                    if candidate.refused is None
                }
                write_render_batch(
                    keep_renders_in,
                    shared_start_out_bar=start,
                    out_profile=out_profile,
                    in_profile=in_profile,
                    candidates=entries,
                )
            except BaseException:
                for candidate_id in published:
                    shutil.rmtree(keep_renders_in / candidate_id, ignore_errors=True)
                (keep_renders_in / RENDER_BATCH_JSON).unlink(missing_ok=True)
                raise
        return tuple(sorted(candidates_by_index.values(), key=rank_key))


def try_plans(
    plans: list[TransitionPlan],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    audio: tuple[Path, Path],
    *,
    context_bars: int,
    binary: Path | None = None,
    keep_renders_in: Path | None = None,
    autodj: AutoDjService,
) -> tuple[Candidate, ...]:
    """Render and score already-proposed plans, best first; all start at the same outgoing bar.

    Renders are removed once read unless the caller passes ``keep_renders_in``: then each candidate's 16-bit mix and
    deck WAVs are copied to ``<dir>/<cid>/`` (``mix.wav``, ``decks/deck<X>.wav``; ``render_path`` names the mix) and
    the caller owns them. A candidate folder already there is refused before any render; nothing is overwritten.
    """
    if not plans:
        raise PairNotTryable("no plans to try")
    _refuse_taken_keep_folders(keep_renders_in, len(plans))
    _audio_stack()  # fail before any render when the extra is missing
    plans = [scored_tempo_mode(plan) for plan in plans]
    audio = _real_audio_paths(audio, (out_profile.stable_id, in_profile.stable_id))
    engine = binary or odj_audio_binary()
    ids = (out_profile.stable_id, in_profile.stable_id)
    with pcm_sources(audio, ids, engine) as natural:
        return _render_final_candidates(
            plans,
            out_profile,
            in_profile,
            audio,
            natural,
            context_bars=context_bars,
            engine=engine,
            keep_renders_in=keep_renders_in,
            autodj=autodj,
        )


def _refuse_taken_keep_folders(keep_renders_in: Path | None, count: int) -> None:
    """Create ``keep_renders_in`` and refuse, before any render, a candidate folder already in it."""
    if keep_renders_in is None:
        return
    keep_renders_in.mkdir(parents=True, exist_ok=True)
    if (keep_renders_in / RENDER_BATCH_JSON).exists():
        raise FileExistsError(
            f"{keep_renders_in} already holds {RENDER_BATCH_JSON}: kept renders are never overwritten"
        )
    taken = [f"c{index + 1}" for index in range(count) if (keep_renders_in / f"c{index + 1}").exists()]
    if taken:
        raise FileExistsError(f"{keep_renders_in} already holds {taken}: kept renders are never overwritten")


def renderable_plans(
    plans: list[TransitionPlan],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    context_bars: int,
    *,
    autodj: AutoDjService,
) -> tuple[list[TransitionPlan], list[str]]:
    """(the plans the render can lay out, why each other one cannot); TryError when none can."""
    kept: list[TransitionPlan] = []
    refused: list[str] = []
    for plan in plans:
        try:
            autodj.layout_of(plan, out_profile, in_profile, context_bars)
            # The plan's own refusals only: the audio is checked by try_plans, so any absolute stand-in works here.
            stand_in = Path(Path.cwd().anchor)
            autodj.compile_render_plan(
                plan, out_profile, in_profile, context_bars, out_audio=stand_in, in_audio=stand_in
            )
        except RenderPlanError as error:
            refused.append(f"{plan.style}: {error}")
            continue
        kept.append(plan)
    if not kept:
        raise PairNotTryable(f"none of {len(plans)} proposals can be rendered: " + "; ".join(refused))
    return kept, refused


def shared_start_out_bar(
    plans: Sequence[TransitionPlan],
    out_profile: TrackProfile,
    in_profile: TrackProfile,
    context_bars: int,
    *,
    autodj: AutoDjService,
) -> float:
    """The one outgoing bar every render of a job starts at: the earliest any of its plans needs, so all candidates
    share a clock (switching keeps the playback position). Anything drawn over a render must use this, not a plan's own."""
    return min(autodj.layout_of(p, out_profile, in_profile, context_bars).start_out_bar for p in plans)


def try_pair(  # noqa: PLR0913 - the public bench operation has keyword-only execution controls
    out_id: str,
    in_id: str,
    *,
    n: int = 6,
    context_bars: int = 4,
    data_dir: Path,
    source: TrackSource | None = None,
    binary: Path | None = None,
    keep_renders_in: Path | None = None,
    autodj: AutoDjService,
) -> TryResult:
    """Propose ``n`` candidates, render and score each, return them ranked."""
    tracks = source or EngineTrackSource(Path(data_dir), autodj)
    out_profile, in_profile = tracks.profile(out_id), tracks.profile(in_id)
    proposed = autodj.propose_transition(out_profile, in_profile, out_deck=OUT_DECK, in_deck=IN_DECK, top=n)
    plans = [autodj.parse_plan(p["plan"]) for p in proposed["proposals"]]
    if not plans:
        skips = proposed.get("not_offered") or []
        first_reason = skips[0].get("reason") if skips else None
        suffix = f"; {first_reason}" if first_reason else ""
        raise PairNotTryable(
            f"no valid transition proposed for {out_id} -> {in_id} ({proposed['considered']} considered{suffix})"
        )
    proposed_count, proposed_plans = len(plans), plans
    plans, refused = renderable_plans(plans, out_profile, in_profile, context_bars, autodj=autodj)
    candidates = try_plans(
        plans,
        out_profile,
        in_profile,
        (tracks.audio_path(out_id), tracks.audio_path(in_id)),
        context_bars=context_bars,
        binary=binary,
        keep_renders_in=keep_renders_in,
        autodj=autodj,
    )
    candidates = _attach_planner_confidence(candidates, proposed, autodj)
    glides = sum(plan.tempo_mode == "glide_to_in" for plan in proposed_plans)
    notes = (
        f"{proposed_count} of {n} requested candidates proposed ({proposed['considered']} considered)",
        *(
            (f"{glides} glide_to_in plan(s) scored as sync_to_out: glide plans are not scored yet (#15001)",)
            if glides
            else ()
        ),
        *(f"not rendered: {reason}" for reason in refused),
    )
    return TryResult(out_id=out_id, in_id=in_id, candidates=candidates, scorer_version=SCORER_VERSION, notes=notes)
