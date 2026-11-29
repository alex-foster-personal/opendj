"""Stem durable-codec sizing vs the source file.

PUBLICATION AUTHORITY (#11441): new canonical-store generations are admitted
by bundle_lock.publish_bundle using publication_quality and artifact_quality.
Each part must be MP3 CBR within every byte-probed source quality axis and
within the 256 kbps ceiling. Each part's bytes must not exceed the source.
Schema-v3 quality_policy is authoritative; historical size_policy and
codec_fallback, whole-set budgets and explicit lossless requests never exempt
publication. The encoder/audit helpers below retain their historical behavior
for legacy data and control outputs outside the canonical store.


WHOLE SET <= TRACK (STEM-8231, the maintainer, Mon 2 Nov 2026): all four stems of a track
TOGETHER must be no bigger than the source audio file. This replaces STEM-57's
"each stem no bigger than the input file", which let a set reach about 4.3x
the track (measured on silver: 1,123 MP3 bundles 38.4 GB plus 77 FLAC bundles
4.6 GB). The rule, for every known source format, lossy or lossless:
  * every part is MP3 (FLAC parts cannot fit four into one source), LAME CBR
    at the nearest MP3_CBR_LADDER rate at or under floor(source_kbps / 4)
    (mp3_whole_set_cbr_kbps): 320 kbps source -> 80, 256 -> 64, 128 -> 32,
    a ~900 kbps FLAC -> 224
  * each part's byte budget is floor(source_bytes / 4)
    (whole_set_part_budget_bytes); a part over it steps down the ladder one
    rate at a time (the safety rung), so the four parts can never sum past
    the source
  * NEVER BELOW 64 kbps per part (MP3_WHOLE_SET_MIN_KBPS; the maintainer, Mon 2 Nov
    2026 ~22:45Z, multiple choice: "64 kbps floor"). Under 64 kbps
    libsndfile's LAME writes no Info/LAME header frame, so a decoder cannot
    trim the encoder delay and the part plays late against its track
    (measured: 576 samples under CoreAudio, 1105 under mpg123 and ffmpeg; 0
    at 64 kbps and up). So a source under 256 kbps gets 64 kbps parts and
    its set may exceed the source (about 2x for a 128 kbps source); that is
    the only case the safety rung stops at the floor instead of fitting
  * BASS AND DRUMS NEVER BELOW 96 kbps (MP3_RHYTHM_PARTS, MP3_RHYTHM_MIN_KBPS;
    the maintainer, Tue 3 Nov 2026 ~00:55Z, after listening to labelled bass and drums
    samples at current / 128 / 96 / 64 kbps: "96k is the one"). Each of those
    two parts is CBR at max(whole-set rate, 96); vocals and other keep the
    whole-set rate with the 64 kbps floor (mp3_part_floor_kbps). The set can
    exceed the source when a floor forces it, never otherwise
  * stem_set_size_ratio records sum(parts) / source on every bundle
The STEM-57 text below is kept for history; where it says "rung 1 is 320 CBR
or V0", read "rung 1 is the whole-set CBR".

Sources in this library are mostly ~320 kbps MP3. Writing PCM WAV or even
192 kbps *per stem* Opus makes each part (and the four-stem bundle) far larger
than the input -- that is a product bug for deck mute/solo storage, not a
quality win. Separation already destroyed more than the codec will.

Policy for LOSSY durable stems (opus):
  * target total bitrate across the four parts ~= source effective bitrate
  * each encoded part should land <= source file bytes (target, not a hard
    gate -- see "Size-vs-source is a KPI/TARGET" below)
  * FLAC/WAV control arms outside the canonical store are exempt from the
    legacy encoder size check (eval / SI-SDR only). Canonical publication
    always enforces the byte-derived quality policy, even for explicit requests.

Policy for the RoFormer 2-stem spike (flac/mp3), source format decides the
output codec -- no local post-pass ever needed, the runner emits the right
format itself, in-container:
  * source is lossless (flac/wav/aif/aiff) -> FLAC at the source bit depth
  * source is lossy (mp3/m4a) -> MP3, bitrate <= source bitrate: LAME 320
    CBR when the source itself is >= 320 kbps (320 CBR then literally cannot
    exceed it), else LAME V0 VBR (LAME's own ~245 kbps documented average)
  * an unrecognised source extension is a policy gap, not a guess: raise
  * the mp3 check above reuses the same "part bytes <= source bytes" target
    as opus (mp3 lives in LOSSY_SIZE_GATED too)

Two-rung MP3 encode ladder (closes the V0/near-320 size-ceiling gap):
  LAME V0 VBR has NO bitrate ceiling -- it targets a quality level, not a
  cap, so a separated stem (an isolated instrumental especially, which can
  be harder to encode than the original mix) can land ABOVE the V0 rung's
  own ~245 kbps average, and therefore above the source file's bytes for a
  source that only just missed the 320 CBR branch (observed: sources at
  ~257-262 kbps). The native 320 CBR branch is not immune either: a source
  whose own probed kbps is only fractionally above 320 can still be
  fractionally beaten by its own 320 CBR stem once container overhead is
  counted. Both are the SAME failure shape -- rung 1 has no hard ceiling
  relative to THIS source -- so both get the same fix:
    * rung 1 is unchanged (mp3_lame_settings_for_source_kbps, as above)
    * if rung 1's encoded bytes for a stem exceed the source file's bytes
      (lossy_stem_exceeds_source), re-encode that ONE stem once more, at
      the nearest standard CBR <= floor(source_kbps) from MP3_CBR_LADDER
      (mp3_rung2_cbr_kbps) -- a CBR encode at or under the source's own
      average kbps is guaranteed under source bytes for equal duration
    * no ladder rung fits under a source below MP3_CBR_LADDER's floor
      (32 kbps, the MPEG-1 Layer III minimum): raise

Size-vs-source is a KPI/TARGET, not a hard gate (revised design, see
StemSizeViolation below): assert_lossy_stems_not_larger_than_source no
longer raises when a stem lands over the source's bytes after the ladder --
it RETURNS the violations instead, so the runner keeps the file, records
the overage, and moves on. This applies even at the terminal rung (rung 2):
if rung 2 still lands over source bytes, that is logged as a target miss,
not a hard failure. What DOES stay hard (unrelated to size, never touched
by this demotion): the codec must be the one the policy picked, the encoded
duration must match the source, and the file must decode cleanly -- those
are correctness invariants, not a target. A caller passing a non-positive
source_bytes/source_kbps is still a contract bug and still raises
(StemSizeError/ValueError) -- only a genuine size overage is downgraded
from raise to record.

WHAT THIS MODULE DOES NOT DECIDE (scope, added Mon 31 Aug 2026 UTC): every rule
above is denominated in BYTES, encoded part bytes against source file bytes.
Nothing here is a claim about DECODE TIME, GPU time, or deck-load latency,
and the mp3 rung has never meant "the fast path". Measured Mon 31 Aug 2026
(private-path-redacted; three real 4-stem bundles,
4-way concurrent decodeAudioData, median of 3, system WKWebView on an M2
Pro): mp3-320k stems decode 1.3x to 1.5x SLOWER than flac stems
(2193/2529/1809 ms against 1459/1942/1372 ms). The two axes genuinely
disagree, and the size axis is the one this module governs: on those same
three bundles the mp3 rung is 1.6x to 2.3x SMALLER (52.6/64.9/47.7 MB
against 85.2/122.4/108.5 MB), and every flac part would land OVER its own
mp3 source file while every mp3 part stays under it. So the decode finding
is a real SECOND cost, not a refutation of this one: switching a lossy
source to flac stems to buy decode time would reintroduce exactly the
bundle-larger-than-source bug this module exists to prevent. If the decode
cost is worth paying down, the measured candidates are an AAC rung or
@wasm-audio-decoders/mpeg in workers (that cell is UNMEASURED, and no
number is guessed for it), not a flip of stem_output_codec_for_source_ext.
Both orderings are pinned by tests/test_stem_size_policy.py's
"measured orderings" section, against real library bytes.

MINI-PRD
--------
  ✔︎ ✅ 🎯 opus kbps per stem is derived from source effective kbps
    [if] source is 320 kbps [then] each stem encodes at 80 kbps (320/4)
    [if] source is 128 kbps [then] floor at OPUS_MIN_KBPS (still usable)
    [if] source is 256 kbps [then] 64 kbps per stem

  ✔︎ ✅ 🎯 post-encode size CHECK for lossy durable parts (KPI/target, not a
    hard gate -- see the module docstring's revised design)
    [if] any stem part bytes > source bytes [then] it comes back as a
      StemSizeViolation in the returned list -- no raise, the file is kept
    [if] no part exceeds [then] an empty list, same as always
    [if] codec is flac/wav (control) [then] skip the check entirely (empty
      list, never evaluated as a violation)
    [if] source_bytes is non-positive [then ⛔️] raise StemSizeError -- a
      caller contract bug, not a size target miss

  ✔︎ ✅ 🎯 output codec decided from the source extension
    [if] source ext is .flac/.wav/.aif/.aiff [then] "mp3" (STEM-8231; was "flac")
    [if] source ext is .mp3/.m4a [then] "mp3"
    [if] source ext is anything else [then ⛔️] raise UnknownSourceFormatError

  ✔︎ ✅ 🎯 whole set <= track: per-part CBR and byte budget (STEM-8231)
    [if] source_kbps is 320 [then] "lame_80kbps_cbr" (256 -> 64)
    [if] source_kbps is ~900 (FLAC) [then] "lame_224kbps_cbr"
    [if] source_kbps is under 256 [then] the 64 kbps floor, "lame_64kbps_cbr"
    [if] the part is bass or drums [then] never under 96 kbps (320 -> 96,
      896 -> 224); vocals and other keep the 64 kbps floor
    [if] source_bytes is 1000 [then] each part's budget is 250 bytes

  ✔︎ ✅ 🎯 rung-2 CBR ladder decision (pure; the runner does the re-encode)
    [if] a rung-1 stem part is <= source bytes [then] lossy_stem_exceeds_source
      is False, no rung 2 needed
    [if] a rung-1 stem part is > source bytes [then] lossy_stem_exceeds_source
      is True, and mp3_rung2_cbr_kbps returns the nearest standard CBR
      (320/256/224/192/160/128/.../32) <= floor(source_kbps)
    [if] a 128 kbps source's rung-1 part is over source bytes [then] rung 2
      is 128, never a raise after the GPU work is spent
    [if] source_kbps floors below MP3_CBR_LADDER's lowest rung (32)
      [then ⛔️] raise StemSizeError -- no MPEG-1 Layer III rate fits

  ✔︎ ✅ 🎯 the lossy rung is chosen on BYTES, and the measured decode
    penalty does not overturn it
    [if] source ext is .mp3 [then] the codec stays "mp3", even though mp3
      stems measured 1.3x to 1.5x slower to decode than flac stems
    [if] the flac rung were taken for an mp3 source to buy decode time
      [then] every measured part lands OVER source bytes, which is the
      product bug this module exists to prevent
    [if] someone cites a decode-speed claim to this module [then ⛔️] it is
      out of scope here: this module never ranked codecs by speed

  ✔︎ ✅ 🎯 per-part size ratio (for meta.json / status reporting)
    [if] part_bytes == source_bytes [then] lossy_stem_size_ratio returns 1.0
    [if] part_bytes is double source_bytes [then] it returns 2.0

  Historical legacy whole-set checker (#9664), superseded for publication by #11441:
    [if] by-source parts measure as flac for an mp3 source [then ⛔️] StemQualityError
    [if] an external control asked for flac [then] its legacy size check is exempt
    [if] a part measures under its floor (64, or 96 for bass/drums) [then ⛔️] StemQualityError
    [if] the set is over the source and a part over its budget sits above its
      floor [then ⛔️] StemQualityError
    [if] the set is over the source only because the floors force it [then] it passes

  ✔︎ ✅ 🎯 a stem-set is COMPLIANT only by measured presence (STEM-10946)
    [if] any part's bytes are FLAC and the source is .mp3 [then] VIOLATION, axis codec
    [if] the manifest records no source_bytes/source_kbps [then] UNKNOWN, never COMPLIANT
    [if] every part is mp3 at or under its target and the set fits [then] COMPLIANT

-Claude
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

# Four demucs parts. Keep in sync with stem_artifacts.STEM_PARTS.
STEM_PART_COUNT: int = 4
OPUS_MIN_KBPS: int = 48
OPUS_MAX_KBPS: int = 128  # never one stem alone near a 320k source
LOSSY_SIZE_GATED: frozenset[str] = frozenset({"opus", "mp3"})
CONTROL_CODECS: frozenset[str] = frozenset({"flac", "wav"})

# RoFormer 2-stem spike: source format -> output codec policy.
LOSSLESS_SOURCE_EXTS: frozenset[str] = frozenset({".flac", ".wav", ".aif", ".aiff"})
LOSSY_SOURCE_EXTS: frozenset[str] = frozenset({".mp3", ".m4a"})
MP3_CBR_KBPS: int = 320  # LAME 320 CBR rung; below this, LAME V0 VBR instead

# Rung-2 standard CBR ladder (descending): every MPEG-1 Layer III CBR rate.
# It reached down only to 192 until Fri 9 Oct 2026, so every 128 kbps source
# (the most common lossy rate in DJ libraries) raised AFTER separation had
# already spent the GPU time (Sentry on #6203). A CBR rate at or under the
# source's own kbps cannot lose information the source still had, so the
# lower rungs carry no quality risk the source did not already carry. Only a
# source under 32 kbps (the format's floor) has no fit and raises.
MP3_CBR_LADDER: tuple[int, ...] = (320, 256, 224, 192, 160, 128, 112, 96, 80, 64, 56, 48, 40, 32)
# STEM-8231's per-part floor: the lowest rate whose LAME encode carries the
# Info header that lets decoders trim encoder delay (see the module docstring).
MP3_WHOLE_SET_MIN_KBPS: int = 64
# Bass and drums get a higher floor (the maintainer, Tue 3 Nov 2026 ~00:55Z, after
# listening to labelled bass and drums samples at current/128/96/64 kbps:
# "96k is the one"). Vocals and other keep MP3_WHOLE_SET_MIN_KBPS.
MP3_RHYTHM_PARTS: frozenset[str] = frozenset({"bass", "drums"})
MP3_RHYTHM_MIN_KBPS: int = 96
# STEM-8686 (Wed 4 Nov 2026, supersedes STEM-8231's size rule): every
# part is at least 256 kbps. Under it the LAME lowpass cuts the parts' sum off
# from the track above 8 kHz and the maintainer hears the stems as tinny: PR #8424
# measured 64 kbps CBR parts nulling 3.0 dB in 8-16 kHz against 29.9 dB for
# lossless parts, and the ~256 kbps library bundles median 17.8 dB. On white
# noise (the worst case) 192 kbps nulls 7.9 dB and 256 nulls 11.9, so 256 is
# the lowest rate that clears stem_fidelity's 10 dB pass line.
MP3_PART_QUALITY_MIN_KBPS: int = 256

# Measured-vs-target bitrate slack for an MP3 part judged against its STEM-8231
# CBR: the ID3/Info frames add a few percent over the bare stream. Moved here
# from apps.stems.recompress so the recompress pass and the audit share one value.
AT_POLICY_KBPS_SLACK: float = 1.05
WHOLE_SET_LAYOUT: str = "demucs4"
AUDIT_COMPLIANT: str = "COMPLIANT"
AUDIT_VIOLATION: str = "VIOLATION"
AUDIT_UNKNOWN: str = "UNKNOWN"
AXIS_CODEC: str = "codec"
AXIS_BITRATE: str = "bitrate"
AXIS_SIZE: str = "size"

# Parent #6573 output ceiling (option A): product stems are MP3 CBR never above
# min(probed source kbps, CEILING). Lossless sources use CEILING itself.
STEM_OUTPUT_CEILING_KBPS: int = 256
STEM_OUTPUT_MIN_SOURCE_KBPS: int = 32
STEM_OUTPUT_MAX_SAMPLE_RATE_HZ: int = 44100
PRODUCT_STEM_CODEC: str = "mp3"


class StemSizeError(ValueError):
    """A durable-stem-policy CALLER contract is violated (non-positive size/
    duration/bitrate, or no ladder rung fits). Never raised for a stem that
    merely landed over source bytes -- see StemSizeViolation for that."""


class UnknownSourceFormatError(ValueError):
    """A source file extension has no output-format policy (fail fast, no guessing)."""


class StemQualityError(ValueError):
    """A staged stem-set breaks the whole-set rule (STEM-8231) and must not be
    published: wrong codec for its request, a part under its kbps floor, or a set
    over the source that a floor does not force. Raised by the publisher before
    the swap, so the store keeps whatever it held before (#9664)."""


@dataclass(frozen=True)
class MeasuredStemPart:
    """One staged part as measured from its own bytes, never from the producer's word."""

    container: str  # "mp3" | "flac" | "wav", from the container's magic bytes
    size_bytes: int
    duration_s: float  # frame_count / sample_rate from the container headers


def effective_bitrate_kbps(size_bytes: int, duration_s: float) -> float:
    """Size-over-duration kbps (same honesty rule as apps.shared.audio_quality)."""
    if size_bytes <= 0:
        raise ValueError(f"size_bytes must be positive, got {size_bytes}")
    if duration_s <= 0:
        raise ValueError(f"duration_s must be positive, got {duration_s}")
    return size_bytes * 8 / duration_s / 1000


def opus_kbps_per_stem(source_kbps: float) -> int:
    """Per-stem Opus bitrate so four stems ~= source total bitrate.

    Cap and floor keep a single stem from matching a warehouse MP3 alone, and
    keep very low sources from becoming unusable for mute/solo listening.
    """
    if source_kbps <= 0:
        raise ValueError(f"source_kbps must be positive, got {source_kbps}")
    raw = round(source_kbps / STEM_PART_COUNT)
    return max(OPUS_MIN_KBPS, min(OPUS_MAX_KBPS, raw))


def opus_ffmpeg_audio_args(source_kbps: float) -> list[str]:
    """ffmpeg ``-c:a libopus -b:a …`` args for one stem at the policy bitrate."""
    kbps = opus_kbps_per_stem(source_kbps)
    return ["-c:a", "libopus", "-b:a", f"{kbps}k"]


@dataclass(frozen=True)
class SourceQuality:
    """Probed audio stream facts for a source file (parent #6573). Never infer
    these from the path suffix alone; a caller probes the stream first."""

    container: str
    codec: str
    lossless: bool
    sample_rate_hz: int
    bit_depth: int | None
    channels: int
    duration_s: float
    size_bytes: int

    def effective_kbps(self) -> float:
        return effective_bitrate_kbps(self.size_bytes, self.duration_s)


@dataclass(frozen=True)
class StemOutputSpec:
    """One durable stem encode target derived from ``stem_output_spec``."""

    codec: str
    bitrate_kbps: int
    bitrate_mode: str
    sample_rate_hz: int


def _refuse_unprobeable_source(source: SourceQuality) -> None:
    if source.codec in ("", "unknown") or source.container in ("", "unknown"):
        raise StemSizeError(
            f"unprobeable source container/codec: {source.container!r}/{source.codec!r}"
        )
    if source.size_bytes <= 0 or source.duration_s <= 0:
        raise StemSizeError("unprobeable source: non-positive size or duration")
    if source.sample_rate_hz <= 0 or source.channels <= 0:
        raise StemSizeError("unprobeable source: non-positive sample rate or channels")


def stem_output_spec(
    source: SourceQuality,
    ceiling_kbps: int = STEM_OUTPUT_CEILING_KBPS,
) -> StemOutputSpec:
    """Pure output target from a probed source (parent #6573, issue #11440).

    Lossy sources encode MP3 CBR at the largest ``MP3_CBR_LADDER`` rate at or
    under min(effective_kbps, ``ceiling_kbps``). Lossless sources encode MP3
    CBR at the largest rate at or under ``ceiling_kbps`` (option A). Sample rate
    is min(44.1 kHz, the source rate). Refuses when the source is
    unprobeable or effective kbps is under 32, before any model or encoder load.
    """
    _refuse_unprobeable_source(source)
    k = source.effective_kbps()
    if k < STEM_OUTPUT_MIN_SOURCE_KBPS:
        raise StemSizeError(
            f"source effective bitrate {k:.2f} kbps is under the "
            f"{STEM_OUTPUT_MIN_SOURCE_KBPS} kbps floor"
        )
    target_kbps = float(ceiling_kbps) if source.lossless else min(k, float(ceiling_kbps))
    bitrate = mp3_rung2_cbr_kbps(target_kbps)
    sample_rate = min(STEM_OUTPUT_MAX_SAMPLE_RATE_HZ, source.sample_rate_hz)
    return StemOutputSpec(
        codec=PRODUCT_STEM_CODEC,
        bitrate_kbps=bitrate,
        bitrate_mode="cbr",
        sample_rate_hz=sample_rate,
    )


def _require_known_source_ext(source_ext: str) -> str:
    ext = source_ext.lower()
    if ext not in LOSSLESS_SOURCE_EXTS and ext not in LOSSY_SOURCE_EXTS:
        raise UnknownSourceFormatError(
            f"no output-format policy for source extension {source_ext!r}; known "
            f"lossless={sorted(LOSSLESS_SOURCE_EXTS)}, lossy={sorted(LOSSY_SOURCE_EXTS)}"
        )
    return ext


def stem_output_codec_for_source_ext(source_ext: str) -> str:
    """Known-extension guard only; the product codec always matches
    ``stem_output_spec`` (MP3). Bitrate and sample rate come from a probed
    ``SourceQuality``, never from the suffix (STEM-8231 whole-set sizing is
    separate: ``mp3_whole_set_cbr_kbps``)."""
    _require_known_source_ext(source_ext)
    return PRODUCT_STEM_CODEC


def mp3_whole_set_cbr_kbps(source_kbps: float) -> int:
    """The per-part CBR for the whole-set rule (STEM-8231): the nearest
    MP3_CBR_LADDER rate at or under floor(source_kbps / STEM_PART_COUNT), but
    never below MP3_WHOLE_SET_MIN_KBPS (64).

    Four parts at that rate carry at most the source's own bitrate whenever
    the source is 256 kbps or more, so for equal duration they sum to at most
    the source's bytes (container padding aside, which the step-down to
    whole_set_part_budget_bytes absorbs). Under 256 kbps the floor wins.
    """
    if source_kbps <= 0:
        raise ValueError(f"source_kbps must be positive, got {source_kbps}")
    ceiling = math.floor(source_kbps / STEM_PART_COUNT)
    fitting = next((cbr for cbr in MP3_CBR_LADDER if cbr <= ceiling), MP3_WHOLE_SET_MIN_KBPS)
    return min(max(fitting, MP3_WHOLE_SET_MIN_KBPS, MP3_PART_QUALITY_MIN_KBPS), mp3_source_cap_kbps(source_kbps))


def mp3_source_cap_kbps(source_kbps: float) -> int:
    """The highest CBR any part may use for this source: the ladder rate at or
    under min(source_kbps, STEM_OUTPUT_CEILING_KBPS), the rule the publication
    gate enforces (STEM-12789, parent #6573: stems never above their source).

    STEM-17122: the STEM-8686 quality floor stops here. A 96 kbps source gets
    96 kbps parts, not 256 kbps parts the gate refuses; at 256 kbps and above
    the cap is 256, so the floor is unchanged where it was measured. It never
    goes under MP3_WHOLE_SET_MIN_KBPS (64): a part under that carries no Info
    header and plays late, so a source under 64 kbps still gets 64.
    """
    return max(mp3_rung2_cbr_kbps(min(source_kbps, float(STEM_OUTPUT_CEILING_KBPS))), MP3_WHOLE_SET_MIN_KBPS)


def mp3_part_floor_kbps(part: str, source_kbps: float | None = None) -> int:
    """The lowest CBR one part may use: 96 kbps for bass and drums (the maintainer,
    Tue 3 Nov 2026, "96k is the one"), 64 kbps for vocals and other, both
    lifted to the 256 kbps quality floor (STEM-8686). Given ``source_kbps``,
    never above that source's cap (mp3_source_cap_kbps, STEM-17122)."""
    size_floor = MP3_RHYTHM_MIN_KBPS if part in MP3_RHYTHM_PARTS else MP3_WHOLE_SET_MIN_KBPS
    floor = max(size_floor, MP3_PART_QUALITY_MIN_KBPS)
    return floor if source_kbps is None else min(floor, mp3_source_cap_kbps(source_kbps))


def mp3_whole_set_step_down_kbps(rung1_cbr: int, floor_kbps: int = MP3_WHOLE_SET_MIN_KBPS) -> tuple[int, ...]:
    """The rates a part may be encoded at, rung 1 first, down to ``floor_kbps``
    (mp3_part_floor_kbps): the safety rung never goes under the part's floor.
    A rung 1 under the floor is lifted to it."""
    for cbr in (rung1_cbr, floor_kbps):
        if cbr not in MP3_CBR_LADDER:
            raise ValueError(f"{cbr} kbps is not an MP3_CBR_LADDER rate {MP3_CBR_LADDER}")
    top = max(rung1_cbr, floor_kbps)
    return tuple(cbr for cbr in MP3_CBR_LADDER if floor_kbps <= cbr <= top)


def mp3_lame_settings_for_source_kbps(source_kbps: float) -> str:
    """Rung 1 of the MP3 encode, as the settings string the manifests record:
    ``lame_<N>kbps_cbr`` with N = mp3_whole_set_cbr_kbps(source_kbps).

    Until STEM-8231 this was 320 CBR or V0 VBR (each part under the source
    alone); the whole-set rule makes it a quarter of the source rate.
    """
    return f"lame_{mp3_whole_set_cbr_kbps(source_kbps)}kbps_cbr"


def mp3_cbr_kbps_from_settings(mp3_settings: str) -> int:
    """N from a ``lame_<N>kbps_cbr`` settings string; anything else raises
    (V0 VBR has no ceiling, so it has no place in the whole-set ladder)."""
    prefix, suffix = "lame_", "kbps_cbr"
    digits = mp3_settings[len(prefix) : -len(suffix)]
    if not (mp3_settings.startswith(prefix) and mp3_settings.endswith(suffix) and digits.isdigit()):
        raise ValueError(f"mp3_settings must be lame_<N>kbps_cbr, got {mp3_settings!r}")
    cbr = int(digits)
    if cbr not in MP3_CBR_LADDER:
        raise ValueError(f"{cbr} kbps is not an MP3_CBR_LADDER rate {MP3_CBR_LADDER}")
    return cbr


def whole_set_part_budget_bytes(source_bytes: int) -> int:
    """floor(source_bytes / STEM_PART_COUNT): the most one part may weigh so
    the whole set stays at or under the source (STEM-8231)."""
    if source_bytes <= 0:
        raise StemSizeError(f"source_bytes must be positive, got {source_bytes}")
    return source_bytes // STEM_PART_COUNT


def stem_set_size_ratio(*, source_bytes: int, part_sizes: Mapping[str, int]) -> float:
    """sum(part bytes) / source bytes -- the number STEM-8231 holds at <= 1.0."""
    if source_bytes <= 0:
        raise StemSizeError(f"source_bytes must be positive, got {source_bytes}")
    return sum(part_sizes.values()) / source_bytes


def lossy_stem_exceeds_source(*, source_bytes: int, part_bytes: int, codec: str) -> bool:
    """True when one lossy stem part alone is already larger than the source.

    Pure per-part check the two-rung ladder uses to decide whether THAT
    stem needs a rung-2 re-encode, before the batch size check
    (assert_lossy_stems_not_larger_than_source) runs across every part.
    Control codecs (flac/wav) are never gated, same as the batch check.
    """
    if codec in CONTROL_CODECS or codec not in LOSSY_SIZE_GATED:
        return False
    if source_bytes <= 0:
        raise StemSizeError(f"source_bytes must be positive, got {source_bytes}")
    return part_bytes > source_bytes


def mp3_rung2_cbr_kbps(source_kbps: float) -> int:
    """Rung 2 of the mp3 encode ladder: the nearest standard CBR from
    MP3_CBR_LADDER that is <= floor(source_kbps).

    Only called after rung 1 (mp3_lame_settings_for_source_kbps) already
    produced a stem part larger than the source file -- V0 VBR has no
    bitrate ceiling, and the native 320 CBR rung can fractionally exceed a
    source that is itself only fractionally above 320 kbps once container
    overhead is counted (see the module docstring). A CBR encode at or
    under the source's own average kbps is guaranteed under source bytes
    for equal duration: bitrate * duration <= source_kbps * duration ==
    source_bytes (up to rounding). The caller (the runner's in-container
    re-encode) still checks the result afterwards -- this function only
    picks the rung, it does not itself guarantee the encoded bytes land
    under it (and per the revised design, even a rung-2 miss is recorded,
    not raised -- see assert_lossy_stems_not_larger_than_source).
    """
    if source_kbps <= 0:
        raise ValueError(f"source_kbps must be positive, got {source_kbps}")
    ceiling = math.floor(source_kbps)
    for cbr in MP3_CBR_LADDER:
        if cbr <= ceiling:
            return cbr
    raise StemSizeError(
        f"no rung in MP3_CBR_LADDER={MP3_CBR_LADDER} fits under source_kbps="
        f"{source_kbps} (floor={ceiling}); the ladder floors at "
        f"{MP3_CBR_LADDER[-1]} kbps -- this is a policy gap, not a guess."
    )


def lossy_stem_size_ratio(*, source_bytes: int, part_bytes: int) -> float:
    """part_bytes / source_bytes -- 1.0 means an exact match, > 1.0 means
    over source. Recorded per stem (whether or not it violates) so
    meta.json/status reporting always has the number, not just a bool."""
    if source_bytes <= 0:
        raise StemSizeError(f"source_bytes must be positive, got {source_bytes}")
    return part_bytes / source_bytes


@dataclass(frozen=True)
class StemSizeViolation:
    """One lossy stem part that landed over the source file's bytes.

    A KPI/target miss to record, not a reason to discard the file -- see
    the module docstring's "Size-vs-source is a KPI/TARGET, not a hard
    gate" section.
    """

    name: str
    part_bytes: int
    source_bytes: int
    ratio: float  # lossy_stem_size_ratio(...) -- always > 1.0 here


def assert_lossy_stems_not_larger_than_source(
    *,
    source_bytes: int,
    part_sizes: Mapping[str, int] | Iterable[tuple[str, int]],
    codec: str,
) -> list[StemSizeViolation]:
    """Every lossy durable stem part that is larger than the source file,
    as a list of StemSizeViolation -- empty when every part fits.

    Size-vs-source is a KPI/target, not a hard gate (see the module
    docstring): this function used to raise StemSizeError on an offender;
    it now RETURNS the offenders instead, so the caller can keep the file
    and record the overage rather than discard a separation that took real
    GPU time to produce. The name kept its original "assert_" prefix
    (matching every existing call site) even though it no longer asserts --
    renaming would only churn imports for no behavioural gain.

    Control codecs (flac/wav) return an empty list unconditionally: they
    exist for scoring, where size was never the product constraint.
    A non-positive source_bytes is still a caller contract bug, not a size
    target miss, and still raises StemSizeError.
    """
    if codec in CONTROL_CODECS or codec not in LOSSY_SIZE_GATED:
        return []
    if source_bytes <= 0:
        raise StemSizeError(f"source_bytes must be positive, got {source_bytes}")
    items = part_sizes.items() if isinstance(part_sizes, Mapping) else part_sizes
    return [
        StemSizeViolation(
            name=name,
            part_bytes=size,
            source_bytes=source_bytes,
            ratio=lossy_stem_size_ratio(source_bytes=source_bytes, part_bytes=size),
        )
        for name, size in items
        if size > source_bytes
    ]


def nearest_mp3_cbr_kbps(kbps: float) -> int:
    """The MP3_CBR_LADDER rate nearest to ``kbps``; a tie goes to the higher rate
    (the ladder is descending and ``min`` keeps the first).

    Nearest, not exact: a bytes-over-duration rate includes the LAME Info frame,
    the ID3 tag and up to two pad frames, which put it a few percent above the
    nominal CBR. Adjacent rungs are at least 8 kbps apart, and that overhead
    stays well under half the gap for parts of 2 s or more.
    """
    return min(MP3_CBR_LADDER, key=lambda rate: abs(rate - kbps))


_PUBLISHABLE_CODECS: tuple[str, ...] = ("mp3", "flac", "wav")


def stem_set_breaches(
    *,
    expected_codec: str,
    declared_codec: str,
    source_bytes: int | None,
    parts: Mapping[str, MeasuredStemPart],
) -> list[str]:
    """One plain-English line per way the measured set breaks STEM-8231; [] when publishable.

    Codec first (declared and per part must equal ``expected_codec``). FLAC/WAV
    asked for by name stop there: size was never their constraint. For MP3 each
    part must sit at or over its floor, and when the set is over the source a
    part over its quarter budget is a breach unless it already sits at its
    floor -- the encoders step such a part down until it fits or hits the floor,
    so the only overage that publishes is one the floors force.
    """
    if expected_codec not in _PUBLISHABLE_CODECS:
        return [
            f"{expected_codec} stems are not publishable to the local store; "
            f"the deck reads {', '.join(_PUBLISHABLE_CODECS)}"
        ]
    breaches: list[str] = []
    if declared_codec != expected_codec:
        breaches.append(f"the result declares {declared_codec} stems but {expected_codec} was expected")
    breaches += [
        f"{part} is {measured.container}, expected {expected_codec}"
        for part, measured in parts.items()
        if measured.container != expected_codec
    ]
    if expected_codec in CONTROL_CODECS or breaches:
        return breaches
    if source_bytes is None:
        raise StemSizeError("source_bytes is required to check an mp3 stem-set")
    budget = whole_set_part_budget_bytes(source_bytes)
    ratio = stem_set_size_ratio(
        source_bytes=source_bytes, part_sizes={part: m.size_bytes for part, m in parts.items()}
    )
    for part, measured in parts.items():
        rung = nearest_mp3_cbr_kbps(effective_bitrate_kbps(measured.size_bytes, measured.duration_s))
        floor = mp3_part_floor_kbps(part, effective_bitrate_kbps(source_bytes, measured.duration_s))
        if rung < floor:
            breaches.append(f"{part} measures {rung} kbps, under its {floor} kbps floor")
        elif ratio > 1.0 and measured.size_bytes > budget and rung > floor:
            breaches.append(
                f"set is {ratio:.2f}x the source; {part} is {measured.size_bytes - budget:,} bytes "
                f"over its {budget:,}-byte budget at {rung} kbps, above its {floor} kbps floor"
            )
    return breaches


def assert_stem_set_publishable(
    *,
    expected_codec: str,
    declared_codec: str,
    source_bytes: int | None,
    parts: Mapping[str, MeasuredStemPart],
) -> None:
    """Raise StemQualityError naming every breach stem_set_breaches finds."""
    breaches = stem_set_breaches(
        expected_codec=expected_codec, declared_codec=declared_codec, source_bytes=source_bytes, parts=parts
    )
    if breaches:
        raise StemQualityError("; ".join(breaches))


@dataclass(frozen=True)
class MeasuredPart:
    """One part as its BYTES prove it: container from the magic, size from stat,
    kbps from bytes over the duration its own MP3 frames give (None for non-MP3)."""

    name: str
    codec: str  # "mp3" | "flac" | "wav" | "opus" | "unrecognised"
    size_bytes: int
    kbps: float | None


@dataclass(frozen=True)
class RecordedSource:
    """What the bundle's writer recorded about its source; any field may be absent."""

    ext: str | None  # ".mp3" etc, lower-cased; None when no source.path
    source_bytes: int | None
    source_kbps: float | None


@dataclass(frozen=True)
class StemSetVerdict:
    status: str  # AUDIT_COMPLIANT | AUDIT_VIOLATION | AUDIT_UNKNOWN
    axis: str | None  # set only for AUDIT_VIOLATION
    reason: str


def _audit_precheck(layout: str, parts: Sequence[MeasuredPart], source: RecordedSource) -> StemSetVerdict | None:
    if layout != WHOLE_SET_LAYOUT:
        return StemSetVerdict(
            AUDIT_UNKNOWN,
            None,
            f"layout {layout!r} is not under the whole-set rule",
        )
    if not parts:
        return StemSetVerdict(AUDIT_UNKNOWN, None, "no parts")
    if source.ext is None:
        return StemSetVerdict(AUDIT_UNKNOWN, None, "no recorded source format")
    try:
        stem_output_codec_for_source_ext(source.ext)
    except UnknownSourceFormatError:
        return StemSetVerdict(AUDIT_UNKNOWN, None, f"no output policy for source {source.ext}")
    for part in parts:
        if part.codec == "unrecognised":
            return StemSetVerdict(
                AUDIT_UNKNOWN,
                None,
                f"{part.name}: bytes are not a known audio container",
            )
    non_mp3 = [p for p in parts if p.codec != "mp3"]
    if non_mp3:
        names = ", ".join(p.name for p in non_mp3)
        codecs = ", ".join(sorted({p.codec for p in non_mp3}))
        return StemSetVerdict(
            AUDIT_VIOLATION,
            AXIS_CODEC,
            f"{codecs} parts ({names}) from a {source.ext} source; the rule wants mp3",
        )
    return None


def classify_stem_set(
    *,
    layout: str,
    parts: Sequence[MeasuredPart],
    source: RecordedSource,
) -> StemSetVerdict:
    """Classify one stem-set against the STEM-8231 whole-set rule from measured bytes."""
    early = _audit_precheck(layout, parts, source)
    if early is not None:
        return early
    source_bytes = source.source_bytes
    source_kbps = source.source_kbps
    if source_bytes is None or source_kbps is None or source_bytes <= 0 or source_kbps <= 0:
        return StemSetVerdict(
            AUDIT_UNKNOWN,
            None,
            "no recorded source quality (size_policy.source_bytes/source_kbps)",
        )
    rung1 = mp3_whole_set_cbr_kbps(source_kbps)
    targets = {p.name: max(rung1, mp3_part_floor_kbps(p.name, source_kbps)) for p in parts}
    over_bitrate: list[str] = []
    for part in parts:
        target = targets[part.name]
        measured = part.kbps
        if measured is None or round(measured) > target * AT_POLICY_KBPS_SLACK:
            shown = "?" if measured is None else str(round(measured))
            over_bitrate.append(f"{part.name} {shown}>{target}")
    if over_bitrate:
        return StemSetVerdict(AUDIT_VIOLATION, AXIS_BITRATE, ", ".join(over_bitrate))
    set_bytes = sum(p.size_bytes for p in parts)
    target_sum = sum(targets[p.name] for p in parts)
    allowance = source_bytes * max(1.0, target_sum / source_kbps) * AT_POLICY_KBPS_SLACK
    if set_bytes > allowance:
        return StemSetVerdict(
            AUDIT_VIOLATION,
            AXIS_SIZE,
            f"set {set_bytes} bytes > allowance {allowance:.0f}",
        )
    return StemSetVerdict(
        AUDIT_COMPLIANT,
        None,
        f"{len(parts)} mp3 parts at policy; set {set_bytes} <= {allowance:.0f} bytes",
    )
