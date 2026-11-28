"""The try-er never opens a compressed track with libsndfile inside the engine process.

The live planner scores candidates on worker threads in the engine. Each one read the outgoing and incoming
track's own audio through soundfile, so an MP3 went through libsndfile's mpg123 decoder in the engine, and a
native fault there killed the engine mid-set. A compressed track is now decoded once, out of process, by the
app's own decoder (``odj-audio``), and the scorer reads that WAV; a track the decoder cannot read is an error on
that pair only.

[if] the try-er gets a compressed track [then] the engine process never opens it with libsndfile, [else stop].
"""

from __future__ import annotations

import os
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import soundfile as sf

from apps.autodj.http import build_service
from apps.autodj.plan import parse_plan
from apps.autodj.propose import propose_transition
from apps.shared import engine_decode
from apps.transition_score import tryer
from apps.transition_score.tryer import PairNotTryable, TryError, odj_audio_binary, pcm_sources
from tests.autodj.fixtures import profile
from tests.transition_score.arrangements import ARRANGEMENT, IN_ARRANGEMENT, IN_BARS
from tests.transition_score.synth import track_audio

pytestmark = pytest.mark.requirement("TRYER-16273")

REPO = Path(__file__).resolve().parents[2]
FIXTURE_MP3 = REPO / "tests/fixtures/app-acceptance/library/01-acceptance-pulse.mp3"
OUT_BPM, IN_BPM = 124.0, 126.0
_AUTODJ = build_service()
try_plans = partial(tryer.try_plans, autodj=_AUTODJ)


@pytest.fixture(scope="module")
def engine() -> Path:
    try:
        return odj_audio_binary()
    except TryError as error:
        if os.environ.get("MDT_REQUIRE_AUDIO_ENGINE_BUILD") == "1":
            raise
        raise pytest.skip.Exception(
            f"UNAVAILABLE: no odj-audio build ({error}); the compressed source path is unmeasured here, not passed"
        ) from error


@pytest.fixture()
def wav(tmp_path: Path) -> Path:
    path = tmp_path / "in.wav"
    sf.write(path, track_audio(IN_BPM, IN_BARS, 62.0, 55.0, 2), 48000, subtype="PCM_16")
    return path


def _plans() -> list[Any]:
    out_profile = profile("fixture-out", bpm=OUT_BPM, arrangement=ARRANGEMENT)
    in_profile = profile("fixture-in", bpm=IN_BPM, key="9A", arrangement=IN_ARRANGEMENT)
    proposed = propose_transition(out_profile, in_profile, out_deck=1, in_deck=2, top=6)
    return [out_profile, in_profile, [parse_plan(p["plan"]) for p in proposed["proposals"]]]


def test_an_mp3_reaches_the_scorer_as_the_engines_wav_and_a_wav_passes_through(engine: Path, wav: Path) -> None:
    """[if] one track is an MP3 [then] the scorer reads a WAV the engine decoded from it, the WAV track is read as
    it is, and the decode is gone afterwards, else stop."""
    with pcm_sources((FIXTURE_MP3, wav), ("fixture-out", "fixture-in"), engine) as natural:
        decoded, passed = natural
        assert decoded.suffix == ".wav", "if the MP3 itself reaches the scorer then libsndfile decodes it in the engine"
        assert passed == wav, "if a WAV is re-decoded then every try pays a decode it does not need"
        info = sf.info(str(decoded))
        assert info.format == "WAV" and info.channels == 2 and info.frames > 0, "if empty then the decode was lost"
    assert not decoded.exists(), "if the decode outlives the try then every prepare leaks a track-sized WAV"


def test_try_plans_hands_the_renderer_the_source_and_the_scorer_the_decode(
    engine: Path, wav: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """[if] try_plans gets an MP3 [then] the renderer still loads the source file and the candidates read the
    engine's WAV, else stop."""
    out_profile, in_profile, plans = _plans()
    seen: list[tuple[tuple[Path, Path], tuple[Path, Path]]] = []

    class Stop(Exception):
        pass

    def record(index: int, plan: Any, job: Any) -> Any:
        seen.append((job.audio, job.natural))
        raise Stop

    monkeypatch.setattr(tryer, "_candidate", record)
    with pytest.raises(Stop):
        try_plans(plans[:1], out_profile, in_profile, (FIXTURE_MP3, wav), context_bars=4, binary=engine)
    (audio, natural) = seen[0]
    assert audio == (FIXTURE_MP3.resolve(), wav.resolve()), "if the renderer gets the decode then it plays a copy"
    assert natural[0].suffix == ".wav" and natural[1] == wav.resolve(), "if not then libsndfile reads the MP3"


def test_an_undecodable_mp3_is_an_error_on_that_pair_naming_the_track(engine: Path, wav: Path, tmp_path: Path) -> None:
    """[if] the engine cannot decode a track [then] PairNotTryable names the track, never the server path, and the
    process is still here to say so, else stop."""
    junk = tmp_path / "secret-folder" / "broken.mp3"
    junk.parent.mkdir()
    junk.write_bytes(b"ID3" + os.urandom(4096))
    with (
        pytest.raises(PairNotTryable, match="fixture-out") as caught,
        pcm_sources((junk, wav), ("fixture-out", "fixture-in"), engine),
    ):
        pass
    assert "secret-folder" not in str(caught.value), "if the path is in the message then it reaches the page"


def test_a_wav_only_pair_never_starts_the_decoder(wav: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """[if] both tracks are WAV [then] no decode runs and no binary is needed, else stop."""

    def refuse(*_args: Any, **_kwargs: Any) -> Path:
        raise AssertionError("if a WAV pair is decoded then every bench try pays two decodes")

    monkeypatch.setattr(engine_decode, "decode_to_wav", refuse)
    with pcm_sources((wav, wav), ("fixture-out", "fixture-in"), Path("/nonexistent/odj-audio")) as natural:
        assert natural == (wav, wav)
