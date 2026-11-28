# Cross-source equivalence: proving two sources' fields are apples-to-apples

Added Tue 28 Jul 2026. Runnable implementation of section 4b of
`(private path)`. the maintainer, verbatim:

> "Did we run logical common sense tests against our understandings of what
> maps to what? ie does RB and MIK tend to agree on X? if they don't -- are we
> sure X=X is Rbx-applex-to-MIK-apples? ... Miss-mapping could be disastrous
> and hard to diagnose later."

Module: `apps/equivalence/`. Consumer-side gate: `apps/shared/equivalence.py`.
(This file was `docs/equivalence-suite.md` until Tue 28 Jul 2026.)

## The standing rule

> **No field feeds the precedence policy without a PASSING verdict.**

A mapping that has not passed an equivalence test is UNVERIFIED. It must not
reach `apps/tags/unify.py` / `docs/tag-unification.md`, and `apps/mik/load.py`
will not write it to `track_fields`. `untested` and `failed` block identically:
the gate is fail-closed, and an absent verdict file blocks everything. The only
way past it is `--i-know-equivalence-is-unverified`, which logs a WARNING naming
every field it waves through and stamps `overridden` on the
`analysis_field_verification` row, so a forced write is never invisible.

Corollary, and it is the part that gets forgotten: **record the test, not just
the result.** A bare "95.3% agreement" cannot tell a later reader whether a new
disagreement is a regression or a re-measurement. Every verdict below carries
its denominator, its normaliser and its reason code for that reason.

## What it is for

An agreement rate is meaningless until you have established that the two
fields mean the same thing, in the same units, on the same scale. The failure
is silent in both directions: a HIGH rate can hide a mapping error, and a LOW
rate is AMBIGUOUS (either one source is wrong, or the fields are not the same
field, and the numbers cannot say which).

So this suite produces a per-field VERDICT, not a percentage. A field is
`passed` only if the scale probe found no mismatch, the normaliser is total
over the observed domain, and no systematic-offset cluster remains.

## Run it

```sh
python -m apps.equivalence run           --data-dir data          # verdicts + report
python -m apps.equivalence probe         --data-dir data --json   # step 1 only
python -m apps.equivalence known-answers --data-dir data --json   # step 5 only
python -m apps.equivalence run           --data-dir data --no-write   # dry run
python -m apps.equivalence run           --data-dir data --no-fuzzy   # exact-path pairs only
```

Outputs, all under `<data-dir>/state/`:

| Path | What |
|---|---|
| `equivalence-verdicts.json` | the gate file `apps.shared.equivalence.EquivalenceGate` reads |
| `equivalence-report.md` | the same content, human-readable |
| `equivalence-disagreements/<field>-disagreements.csv` | EVERY disagreeing row, never a sample |

Exit codes: 0 clean, 2 a field FAILED (a proven mapping bug), 3 a known-answer
check failed or a fixture track did not resolve, 4 a source could not be read.
An UNTESTED verdict is NOT an error exit: "we have not proven this yet" is a
legitimate steady state, and the gate already refuses to write those fields.
Both stores are opened `file:...?mode=ro`; MIK is read-only to us.

### The audio-backed probes, which are NOT part of `run`

Two questions cannot be answered from the two databases at all, because the
evidence is the audio: what MIK's undocumented `ZSONG.ZVOLUME` measures, and
which source errs on the residual key disagreements. Those live in separate
PEP 723 scripts, deliberately outside `run` and outside the repo venv, because
they cost a full decode per track and their answer changes on a timescale of
months, not per commit.

```sh
scripts/mik_audio_resolve.py   --data-dir data                 # who has audio, and how we found it
scripts/mik_volume_identify.py --data-dir data --sample 400    # what ZVOLUME is
scripts/key_third_opinion.py   --data-dir data --control 120   # a third key vote
```

| Path | What |
|---|---|
| `equivalence-audio-map.json` | every MIK row resolved to audio on disk, with its resolution tier and its file mtime against `ZANALYSISDATE` |
| `equivalence-loudness-probe.json` | five candidate loudness quantities per track plus the fit of each against `ZVOLUME` |
| `equivalence-key-third-opinion.json` | the chroma key estimate per disagreeing track, its cluster, and the calibration control |

**The resolvable population is VOLATILE and must be re-measured, never quoted
from here.** MIK-AUDIT section 3 recorded that not one of MIK's 7,006 stored
paths resolved on disk. That is now stale: 575 of 7,026 decoded Apple-bookmark
paths resolved on the first run of `mik_audio_resolve.py`. It is also moving
while the `af--link-repair` workflow relocates files, and moving fast: across
three runs inside 25 minutes on Tue 28 Jul 2026 the resolvable population went
1,531 -> 1,354 -> 1,248 and the highest-confidence bookmark tier went
575 -> 414 -> 66. Any figure below is a point-in-time measurement with its own
stated `n`.

## The five steps, and where each lives

| Step | Module | What it does |
|---|---|---|
| 1 range and cardinality probe | `probe.py` | full-column min/max/distinct/histogram per source per field, plus a mechanical declared-unit plausibility check and a cross-source ratio check |
| 2 total normalisers | `normalisers.py` | every value maps to a canonical value, to `MISSING` via a DOCUMENTED sentinel, or RAISES |
| 3 post-normalisation agreement | `compare.py` | rate with its denominator named, plus a CSV of every disagreeing row |
| 4 systematic-offset detection | `compare.py` | names the delta (semitone, relative-key hop, exactly 2x, exactly 100x, constant additive) and classifies it MAPPING BUG or SUSPECT |
| 5 known-answer harness | `known.py` | a checked-in 10-track fixture with `source-read` / `audit-table` / `needs-maintainer` provenance per expectation |

Key mapping is DELEGATED to `apps/shared/harmonic.py::key_to_camelot`, which
already handles Camelot and musical notation including enharmonics and raises
on unknown input. `normalisers.py` adds only a total pre-pass in front of it
for open-key notation, the `maj`/`min` word suffixes, and sentinels. There is
deliberately one key table in this repo, not two.

## Every normaliser, its convention, and where the convention comes from

A normaliser is TOTAL over its declared unit: every input maps to a canonical
value, maps to `MISSING` via a sentinel that was OBSERVED in the real column, or
RAISES `NormaliseError`. There is no fourth branch, and in particular no
pass-through. `tests/test_equivalence_normalisers.py` fuzzes each one to prove
nothing escapes as a bare `TypeError`/`OverflowError`.

Canonical unit per kind (`normalisers.KIND_CANONICAL`), and the recorded
`normaliser` string in the verdict file is always `<kind>:<unit>-><canonical>`:

| Kind | Canonical form | Convention | Source of truth for that convention |
|---|---|---|---|
| `key` | `Key(pitch_class 0-11, mode)`, notation-free | Camelot `1A` is A-flat minor (pitch class 8), `1B` is B major (11), and `+1` on the wheel is a perfect fifth (`+7` semitones). Comparison is categorical equality on `(pitch_class, mode)`, never on the string | The Camelot wheel as implemented once in `apps/shared/harmonic.py::key_to_camelot`; `normalisers.py` only pre-passes open-key and word suffixes into it |
| `bpm` | beats per minute, float | `bpm` x1, `centi_bpm` x0.01, `milli_bpm` x0.001. Legal input windows 20-400, 2,000-40,000, 20,000-400,000 respectively, checked BEFORE scaling so a centi-BPM column declared as `bpm` fails at step 1 | MEASURED: `djmdContent.BPM` observed 0..18,000 on the real rekordbox DB. `state.db` already divides by 100 on ingest |
| `energy` | `energy_1_10` | 1-10 integer scale, no rescaling applied between `energy_1_10` and `energy_0_4`. They share factor 1.0 precisely BECAUSE no constant reconciles an index with a level; a cross-unit energy pair is a declaration bug to be caught, not silently scaled | MEASURED: MIK `ZSONG.ZENERGY` is 1.0..9.0, `ZENERGYSEGMENT.ZENERGY` reaches 10.0, so the scalar range is a subset of the series range and the declared scale is 1-10 |
| `loudness` | `db_same_family_only` | dBFS peak, RMS dB, LUFS integrated and LUFS short-term all carry factor 1.0 and a cross-family pair is REFUSED by `units_incompatible()` rather than scaled. Four different measurements wearing one word; no constant converts between them | ITU-R BS.1770 (LUFS) vs peak/RMS dB are different quantities by definition. MIK documents none of them, so `ZVOLUME` was `unknown_db_family` and UNTESTED by construction until it was MEASURED against the audio Tue 28 Jul 2026. It is `rms_db`, see the section below |
| `duration` / `time` | milliseconds | `seconds` x1000, `samples_44100` x1000/44100, `samples_48000` x1000/48000. Series are stored time-indexed in ms | `(private path)` |
| `rating` | stars 0-5 | `stars_0_5` x1. `rekordbox_popm_0_255` accepts ONLY `0/51/102/153/204/255` and raises on anything else, because a linear 0-255 read would invent half-stars. `linear_0_255` (a genuinely linear column, if one ever turns up) is x5/255 | ID3v2 POPM defines the byte; MEASURED: `djmdContent.Rating` is 0..5, so the POPM form is what rekordbox writes to FILES, not what it stores in the DB |
| `count` | plain event count | x1. Registered as a real unit so a source-unique count still passes through a total normaliser instead of being trusted raw. `0` is a measurement, never a sentinel | MEASURED: `ZCLIPPEDPEAKCOUNT` 0..88,680 with 4,647 genuine zeros |

Two categories of unit are deliberately not values:

- `ABSENT_UNITS` (`absent`) -- "this source has no such column". Not an error,
  not a value; it yields `untested_no_data`.
- `UNDECIDABLE_UNITS` (`unknown`, `unknown_db_family`) -- the family is knowable
  but the member is not. Guessing is the failure mode this suite exists to
  prevent, so the verdict is UNTESTED.

Sentinels are registered per `(kind, unit)` and only when OBSERVED:
`bpm` 0.0 on all three BPM spellings, `duration` 0.0, MIK `ZKEY` literal `'0'`
(3 rows), rekordbox `ScaleName` literal `'All'` (1 row). Nothing else. An
invented sentinel turns a genuinely unmapped value into `MISSING` and hides the
exact bug the suite is looking for -- which is also why `ZENERGY` has NO
sentinel even though MIK song 5021 is provably un-analysed and still carries
`ZENERGY 4.0`: `4.0` is a real value on 431 other rows, so registering it would
destroy real data. Analysis-absence is detected from `ZTEMPO`/`ZKEY`/segment
count instead.

## Results, Tue 28 Jul 2026 (rekordbox master.plain.db vs Collection10.mikdb)

Pairs: 7,026 MIK rows against 10,178 rekordbox rows gave 4,930 matched MIK
rows onto 4,930 distinct rekordbox rows. Tiers reported separately because two
of three are fuzzy: exact path 3,658, basename 1,144, artist+title 128,
unmatched 2,096.

| Field | Verdict | Basis | Reason code | Post-normalisation agreement |
|---|---|---|---|---|
| `key` | UNTESTED | unverified | `inconclusive_suspect_cluster` | 96.05% of 4,913 comparable (4,719 agree, 194 disagree) |
| `bpm` | UNTESTED | unverified | `inconclusive_suspect_cluster` | 90.86% of 4,913 comparable (4,464 agree, 449 disagree), tolerance 1.0 BPM |
| `energy` | **PASSED** | single_source | `passed_single_source` | none possible: rekordbox has no energy column, so no other source has it |
| `loudness` | **PASSED** | single_source | `passed_single_source` | none possible: rekordbox has no loudness column. Unit MEASURED against the audio, see below |
| `duration` | UNTESTED | unverified | `untested_proxy_field` | 99.86% of 4,929, but the sides are different quantities |
| `rating` | UNTESTED | unverified | `untested_no_data` | 96.92% of 4,930 and it is an ARTEFACT, see below: MIK `ZRATING` is 0 on all 7,026 rows |
| `energy_segments` | **PASSED** | single_source | `passed_single_source` | none possible: no other source has it |
| `clipped_peak_count` | **PASSED** | single_source | `passed_single_source` | none possible: no other source has it |

The same eight fields with the evidence each verdict actually rests on. This is
the table to read before trusting any of these columns; the raw ranges are what
step 1 measured on the full column, not on the matched subset.

| Field | rekordbox raw (`master.plain.db`) | MIK raw (`Collection10.mikdb`) | Normaliser | Largest cluster in the disagreements |
|---|---|---|---|---|
| `key` | `djmdKey.ScaleName`, 10,047 present, 46 distinct raw -> 24 canonical, 1 sentinel (`All`) | `ZSONG.ZKEY`, 7,026 present, 25 raw -> 24 canonical, 3 sentinel (`'0'`) | total, 0 unmapped on either side | `camelot_hop_+1_fifth_up` 46 (23.7%), `parallel_major_minor` 43 (22.2%), both SUSPECT |
| `bpm` | `djmdContent.BPM`, 0..18,000 centi-BPM -> 58..180, 72 sentinel | `ZSONG.ZTEMPO`, 0..172.009, 1 sentinel | total | `half_or_double` 153, 34.1% of disagreements but only 3.1% of the population, SUSPECT |
| `energy` | NO COLUMN, 0 present | `ZSONG.ZENERGY`, 7,026 rows, 0 NULL, 1.0..9.0, 9 distinct, no sentinel | total, 0 unmapped | n/a. Evidence is the probe plus scalar-inside-its-own-series containment |
| `loudness` | NO COLUMN | `ZSONG.ZVOLUME`, -31.205..-3.860, 5,378 distinct, no NULL, mean -11.677 sd 2.227 | total, `rms_db`, MEASURED not declared | n/a. Evidence is the probe plus the audio identification below |
| `duration` | `djmdContent.Length`, 0..8,264 s, 11 sentinel | `MAX(ZSTARTTIME + ZLENGTH)`, 4.211..1008.559 s | total | 7 scattered additive, no cluster |
| `rating` | `djmdContent.Rating`, 0..5, 6 distinct | `ZSONG.ZRATING`, **0 on all 7,026 rows, ZERO VARIANCE** | total | `additive_+5` 89, an artefact of the constant column |
| `energy_segments` | n/a | 58,948 spans over 7,019 tracks, energy 1.0..10.0 | total | structure sound: 0 non-monotonic, 0 overlapping, 0 non-positive lengths |
| `clipped_peak_count` | n/a | 0..88,680, 740 distinct, 2,379 non-zero | total | n/a |

No CROSS-SOURCE field passed. That is the correct result, not a failure of the
suite: no two-source mapping has yet been proven apples-to-apples, so under
`apps/shared/equivalence.py` none of those fields may be written.

A non-passing verdict reports `basis: unverified`, never `cross_source`. Having
run a comparison and found it inconclusive is not evidence that two sources
were cross-validated, and the consumer gate rejects an entry that claims
otherwise.

The reason codes are deliberately distinct because ABSENT is not FAILED.
`untested_no_data` means one side has no data and there is nothing to fix.
`untested_proxy_field` means the two sides are not the same quantity.
`inconclusive_suspect_cluster` means the columns are comparable but patterned
disagreement remains unadjudicated. Only a real unit or convention error
yields `failed`.

## Source-unique fields, and the `basis` field

Four MIK fields have no rekordbox counterpart at all, so no agreement rate can
exist for them: the energy SCALAR (`energy`), MIK's loudness (`loudness`), the
energy TIME SERIES (`energy_segments`) and MIK's clipping count
(`clipped_peak_count`). Blocking
them for want of an agreement rate would lose the only copy of the series
anywhere in the toolchain, so the suite emits verdicts for them on a narrower,
explicitly-labelled basis.

For a source-unique field the suite runs step 1 (full-column range and
cardinality probe) and step 5 (normaliser totality), OMITS step 3
(cross-source agreement) because there is nothing to agree with, and for a time
series adds the structural invariants a scalar does not have.

### The declaration list decided the verdict, which was a bug in itself

`energy` used to be declared as a cross-source `FieldPair` whose LEFT side was
`unit="absent"`, so it reported `untested_no_data` forever, while the energy
SERIES -- equally MIK-only, same quantity, same source -- passed on the
single-source basis. Two different verdicts for one column, decided by which
Python list it happened to sit in. It is now a `SingleSourceField` and reaches
`passed` / `single_source`, in spellings byte-identical to the series so the
consumer gate needs no new enum value.

Moving it exposed a second hole worth remembering: `known.py` built its fixture
target index from `FIELD_PAIRS` only, so the move silently downgraded all ten
`mik.energy` expectations to `unresolved` while they still PRINTED as rows in
the report, and `ok` counted unresolved TRACKS rather than unresolved checks. A
check that never ran was being treated as a check that passed. Both are fixed;
the index now reads both lists.

`loudness` was the same mistake wearing a second disguise. It too was a pair
against an absent rekordbox column, and it ALSO carried an undecidable unit, so
fixing either alone would have changed nothing: a field with an unknown unit is
untestable whichever list it sits in, and a field with a known unit is still
untestable as a pair against a column that does not exist. Both had to go, and
the unit had to be MEASURED rather than declared.

### The one cross-check a source-unique scalar CAN have

A scalar with a companion series in the same source is not entirely
unverifiable. `audit_scalar_against_series` uses the only leverage available:

- **Containment, and it GATES.** The scalar must lie inside its own series'
  observed range. MEASURED: it does, on all 7,019 tracks holding both, 0 above
  the max and 0 below the min. A scalar that escapes that range is the
  DJ.Studio `energyLevelNr` failure in scalar form (an INDEX stored where a
  value belongs, SKILL 4b's worked example), and with no second source nothing
  else would catch it. That case returns `failed` / `failed_mapping_bug`.
- **Derivability, informational only.** The scalar is NOT a stored statistic of
  the series: the best-fitting hypothesis is the duration-weighted p75 at 65.35%
  exact match (max 40.08%, duration-weighted mode 52.2%, median 50.9%,
  arithmetic mean 26.1%), and a percentile sweep peaks at 65.88% around q=0.72
  with no sharp peak. That flat profile is what "not derivable" looks like, so
  the two columns are not redundant and neither reconstructs the other. 7 tracks
  carry a scalar with no series at all, which is a second independent reason to
  keep both.

**Exact spellings the consumer must match** (`apps/equivalence/single_source.py`):

| Key | Values |
|---|---|
| `status` | `passed` / `failed` / `untested`, unchanged, so the existing gate needs no new enum |
| `basis` | `cross_source`, `single_source`, or `unverified` when nothing was verified |
| `suite_status` | `passed_single_source` for a single-source pass, `failed_structure` for a broken series |
| `shape` | `scalar` or `time_series` |
| `agreement` | always `null` for a single-source field, with `agreement_omitted_because` saying why |

A single-source pass is deliberately NOT spelled `passed` in `suite_status`. It
is weaker evidence than two-source agreement, and nobody reading the verdict
file in six months should be able to mistake a one-sided probe for
cross-validation.

## What MIK's `ZSONG.ZVOLUME` actually is: RMS dB, measured

`ZVOLUME` was declared `unknown_db_family`, which made loudness UNTESTED by
construction. That was the honest verdict but it was also a dead end: the field
was blocked by a DOCUMENTATION gap, not by a measurement failure. MIK documents
no unit, so the unit was identified empirically, against the audio
(`scripts/mik_volume_identify.py`).

Method: for every MIK row whose file exists, ONE full-decode ffmpeg pass giving
sample-peak dBFS and RMS dB (`astats`) plus true-peak dBTP, integrated LUFS and
loudness range (`loudnorm`). Then, per candidate, Pearson r, the fitted constant
offset, and the mean absolute error ABOUT that offset. The bar stated up front
was r near 1.0 AND a near-constant offset, because a high r alone is exactly the
trap: a candidate on a different scale correlates perfectly and is still a
different quantity.

**The sample is the finding, so read the rows in order.**

| Subset | n | RMS dB | integrated LUFS | sample peak | true peak | loudness range |
|---|---|---|---|---|---|---|
| every decoded track | 312 | 0.571 | 0.528 | 0.289 | 0.289 | -0.188 |
| current bitrate still matches MIK's own `ZBITRATE` | 148 | **0.919** | 0.832 | 0.452 | 0.428 | -0.301 |
| that, AND file untouched since `ZANALYSISDATE` | 18 | **0.9963** | 0.831 | 0.076 | 0.026 | 0.006 |

Measured over the whole population the answer looks inconclusive at r=0.571.
That is not noise, it is a real confound: **1,481 of 1,531 resolvable files were
modified after MIK analysed them**, so MIK's stored number and our measurement
describe DIFFERENT byte streams. mtime alone is a weak filter, because a pure
ID3 tag write bumps it and MIK itself writes tags back after analysing. The
filter that works is MIK's own `ZSONG.ZBITRATE`, which records the stream MIK
actually decoded: 148 of the 312 still match it within 5%, and 145 do not (the
commonest case is a 320 kbps original now sitting at ~260 kbps).

On that same-encode subset the two Fisher CIs do not overlap (RMS
0.889..0.941 against LUFS 0.775..0.876) and the RMS residual is the smaller of
the two on 100 of 148 tracks, sign test p=2.3e-05. On the strictest subset RMS
is closer on 18 of 18 (p=7.6e-06) with a mean absolute error of **0.155 dB**
about a near-constant **+1.653 dB** offset (sd 0.194, range +1.335..+1.993).
Sample peak and true peak COLLAPSE to r=0.076 and r=0.026 there, so the peak
family is ruled out rather than merely outranked.

**Answer: RMS dB.** Declared `rms_db` in `config.py`, and `loudness` moves to a
`SingleSourceField` for the same reason `energy` did, so it now reads
`passed` / `single_source` / `passed_single_source`.

Two supporting measurements, both cheap and both worth having:

- `ZVOLUME` correlates **+0.648** with `log1p(ZCLIPPEDPEAKCOUNT)` over all 7,026
  rows. It RISES with loudness, so it is a loudness MEASURE and not a
  ReplayGain-style attenuation gain, which would have gone the other way.
- numpy recomputed peak and RMS from raw samples on 20 files and agreed with
  ffmpeg's own `astats` to 5e-07 dB, so ffmpeg is not the only witness to its
  own numbers.

**The caveat is kept rather than corrected away.** The +1.65 dB offset and the
~1.07 slope say MIK's RMS window is not ffmpeg's whole-file window (most likely
it is measured over the analysed span rather than the container). So `ZVOLUME`
is an RMS dB number and must not be treated as interchangeable with a recomputed
RMS at better than about 1 dB. No correction constant is applied, because
inventing one from n=148 would be fabricating precision. What the declaration
buys is the thing that matters: `units_incompatible()` will now REFUSE to
compare it against a LUFS from some future source instead of silently
subtracting two different quantities.

## MAPPING BUGS found, and the fix for each

Four. All four were in OUR understanding of the columns, not in either source,
and every one of them would have been silent: three would have produced a
plausible-looking number and the fourth would have corrupted half a table.

| # | The bug | How it would have shown up | The fix, and where it lives |
|---|---|---|---|
| 1 | rekordbox `djmdContent.BPM` is **centi-BPM**, not BPM (observed 0..18,000) | A 12,500 BPM track, or -- worse -- a silent /100 somewhere downstream that nobody documented | `config.py` declares `unit="centi_bpm"`; `UNIT_INPUT_RANGE[("bpm","centi_bpm")] = (2_000, 40_000)` makes the misdeclaration fail at step 1, before any join. `state.db` already divided by 100 on ingest and is correct |
| 2 | `djmdKey.ScaleName` holds **mixed notation**: 8,152 Camelot rows, 129 musical rows (`Fm`, `Gm`, `F#m`, ... `Fmaj`) and 1 literal `All`. `state.db` carries them raw | A raw string comparison reports `Fm` vs `4A` as a key disagreement when it is the same key. The MIK audit's premise "both sides use identical Camelot vocabulary" was FALSE | `unit="mixed_camelot_musical"`, normalised to `(pitch_class, mode)` via `apps/shared/harmonic.py`; `All` registered as an OBSERVED sentinel. Rescues 8 rows, breaks 0 |
| 3 | rekordbox rating is **0-5**, not the 51-step POPM byte the skill checklist warned about | Dividing a 0-5 rating by 51 yields 0 stars for everything; the skill's own checklist pointed the wrong way | Two units registered separately: `stars_0_5` for `djmdContent.Rating`, `rekordbox_popm_0_255` for the ID3 byte written to FILES. The POPM normaliser rejects any value outside the six legal steps. **This corrects `(private path)`'s checklist** |
| 4 | Converting the energy series to ms by rounding **start and length independently** overlaps 3,545 of 7,019 tracks (50.5%), even though the source has ZERO overlaps | Silent, and it would poison every downstream query over a time series that exists nowhere else | Round BOUNDARIES: `start_ms = round(start_s*1000)`, `end_ms = round((start_s+length_s)*1000)`, `length_ms = end_ms - start_ms`. Leaves 0 overlapping. Pinned in `tests/mik/test_mikdb_read.py` and re-verified in the loaded DB |

None of the four was recorded as a source disagreement, which is the point: a
mapping bug looks exactly like a source disagreement until you check the units.
All four were fixed in the normalisers before the real run, then re-confirmed
against real data.

## Findings that changed what we believed

**1. rekordbox `djmdContent.BPM` is centi-BPM.** Observed range 0..18,000.
Declaring it `bpm` makes the probe fail immediately, before any join, which is
step 1 earning its keep. `state.db` already divides by 100 correctly.

**2. rekordbox `djmdKey.ScaleName` holds THREE notations in one column.**
8,152 rows Camelot (`1A`..`12B`), 129 rows musical (`Fm` 17, `Gm` 17, `F#m` 11,
`Em` 9, `Am` 8, `Dm` 8, `Cm` 7, `Abm` 6, `Dbm` 6, `Bbm` 3, `Bm` 3, `Ebm` 3,
`A` 3, `C` 3, `E` 2, `F` 2, `Ab` 1, `Bb` 1, `D` 1, `Eb` 1, `Fmaj` 1), and one
literal `All` sentinel. `state.db` carries these raw. A string-equality key
comparison therefore reports musical-notation rows as disagreements when
`Fm` IS `4A`.

Quantified on one identical pair set of 4,913 comparable rows:

| Method | Agree | Rate |
|---|---|---|
| naive raw string equality | 4,711 | 95.89% |
| after normalisation | 4,719 | 96.05% |

The bug is real and the fix is strictly correct (8 rows rescued, 0 rows
broken), but it moves the headline by **+0.16 percentage points**, because
only 14 of the 4,913 comparable pairs have rekordbox in musical notation: the
129 musical rows are mostly tracks MIK never matched. Reported plainly so
nobody later over-claims what the notation fix bought.

### Is the MIK-AUDIT 95.3% still 95.3%? Yes, on both bases

the maintainer asked this directly, so it is answered on the audit's OWN pair basis as
well as the suite's, because the denominators differ and a single number
without its denominator is how 95.3% became a headline in the first place.
Reproduced Tue 28 Jul 2026.

| Basis | Left-hand side | Comparable | Naive raw string equality | After normalisation | Disagreements |
|---|---|---|---|---|---|
| A, the audit's | `state.db`, matched by `apps.mik.match` | 4,414 | 4,219 (**95.58%**) | 4,225 (**95.72%**) | 189 |
| B, the suite's | `master.plain.db`, matched by `apps.equivalence.sources` | 4,913 | 4,711 (**95.89%**) | 4,719 (**96.05%**) | 194 |

**Normalisation is not what moves this number.** It buys +0.14 pp on basis A
(6 rows rescued, 0 broken) and +0.16 pp on basis B (8 rescued, 0 broken). The
audit's 95.3% was never materially wrong. What the audit got wrong was its
REASON: it wrote "both sides use identical Camelot vocabulary", and they do
not. rekordbox mixes three notations in `ScaleName`. The claim was false and
the number happened to survive it, which is exactly the silent-failure mode
this suite exists to catch: had those 129 musical rows been concentrated in
the matched set instead of scattered outside it, the same false premise would
have moved the headline by several points.

Basis A also corroborates the audit's confidence finding, which is a genuine
independent check on the matcher: the audit reported 82 of 216 disagreements
(38.0%) below MIK confidence 0.70 with mean 0.733; this reproduction gets 71 of
189 (37.6%) with mean 0.743.

**Does the relative-major/minor detector fire on the disagreements? YES.**
20 of 189 on basis A (10.6%), 23 of 194 on basis B (11.9%). It is real but it
is NOT the dominant pattern, and that is the part worth carrying forward:

| Signature | Basis A (of 189) | Basis B (of 194) |
|---|---|---|
| `camelot_hop_+1_fifth_up` | 45 (23.8%) | 46 (23.7%) |
| `parallel_major_minor` | 37 (19.6%) | 43 (22.2%) |
| `camelot_hop_-1_fifth_down` | 24 (12.7%) | 21 (10.8%) |
| `relative_major_minor` | **20 (10.6%)** | **23 (11.9%)** |
| everything else | 63, long tail | 61, long tail |

Fifth hops outnumber relative-key confusion two to one. A relative-major/minor
mix-up would be the signature of a mode-bit mapping error; a fifth hop is the
signature of dominant-vs-tonic ambiguity between two detectors. Both clusters
are under 1% of the comparable population, neither is confined to one notation,
so neither reaches MAPPING BUG and the verdict stays UNTESTED.

**3. rekordbox rating is 0-5, not the 51-step POPM byte.** `djmdContent.Rating`
is observed 0..5 across 10,177 rows. The `0/51/102/153/204/255` form the skill
checklist warned about is the ID3 POPM byte written to FILES. Both units are
now registered separately, and the POPM normaliser rejects any value that is
not one of the six legal steps.

**4. The residual key disagreements are patterned but not systematic.** 194
disagreements over 4,913 comparable rows: `camelot_hop_+1_fifth_up` 46,
`parallel_major_minor` 43, `relative_major_minor` 23,
`camelot_hop_-1_fifth_down` 21, then a long tail. The relative-major/minor
detector DOES fire, on 23 rows (11.9% of disagreements, 0.47% of the
population). None of these clusters is large enough to prove a unit or
convention error, and none is confined to a single notation, so they are
SUSPECT rather than MAPPING BUG: a fifth-hop or a mode flip between two key
detectors is exactly what dominant-vs-tonic and third-detection ambiguity look
like. They need adjudication by ear, not a code change.

**Which source is right on those 194 rows is NOT something this suite claims,
and the prior assumption was backwards.** The only rigorous peer-reviewed
benchmark, Knees et al. (ISMIR 2015, GiantSteps Key, n=604, MIREX weighted),
ranks rekordbox **79.55 above** MIK **74.60**
(`(private path)`). So "MIK is the
authoritative key source" was never established, and a disagreement is not
evidence for MIK. The agreed arbitration is MIK's own per-track confidence, not
a flat source ranking: MIK wins at `ZKEYSEGMENT.ZCONFIDENCE >= 0.90`, rekordbox
wins below 0.70, and the 0.70-0.90 band is flagged rather than silently
resolved. This suite reports the number and the cluster; it does not pick a
winner, and no precedence policy should either while the verdict is
INCONCLUSIVE.

### A third opinion was tried on those clusters. It did NOT break them

Two sources cannot break their own tie, so a third vote that neither source can
influence was computed locally: `scripts/key_third_opinion.py`, a CQT chroma
plus Krumhansl-Schmuckler template match over a 150 s window, run on every
disagreeing track whose audio still exists.

**Read the calibration before the tallies.** The estimator was first run on a
control sample of pairs where rekordbox and MIK AGREE, because a vote whose
accuracy against a known consensus is unmeasured is not evidence at any tally.
It reproduces that consensus on **63 of 106 control tracks, 59.4%** (67.8% even
when its two template sets agree with each other). That is the ceiling on
everything below, and it is a low ceiling: a textbook chroma detector is weaker
than either commercial tool, exactly as expected.

| Cluster | with audio | agrees rekordbox | agrees MIK | agrees neither | of those that picked a side | binomial p |
|---|---|---|---|---|---|---|
| `camelot_hop_+1_fifth_up` | 22 | 7 | 3 | 12 | 70% rekordbox | 0.34 |
| `parallel_major_minor` | 27 | 11 | 9 | 7 | 55% rekordbox | 0.82 |
| `relative_major_minor` | 13 | 2 | 5 | 6 | 29% rekordbox | 0.45 |
| `camelot_hop_-1_fifth_down` | 10 | 3 | 1 | 6 | 75% rekordbox | 0.63 |
| all clusters pooled | 104 | 33 | 24 | 47 | 58% rekordbox | 0.29 |

**Conclusion, and it is the conservative one: every cluster SPLITS, so all of
them stay SUSPECT and `key` stays UNTESTED.** No cluster reaches the "agrees
overwhelmingly with one side" bar that would have made it evidence about which
source errs in that mode. Every binomial p is >= 0.29, i.e. indistinguishable
from a coin flip at these sample sizes, and the pooled 33-24 lean toward
rekordbox is not significant either. The 26-55% "agrees with neither" rate needs
no special explanation: the estimator is wrong about 40% of the time on tracks
where the two commercial tools AGREE, so a third-party miss is its expected
behaviour, not a signal about the pair.

Two honest limits on top of that. 141 of the 194 disagreements matched at the
fuzzy `basename` tier and 30 at `artist_title`, so on some rows a mis-pairing
could itself be the "disagreement" (the exact-path subsets are 3, 5, 0 and 2
rows, far too few to separate). And 29 tracks failed to decode at all, almost
all iCloud-offloaded placeholders that `os.path.isfile` reports as present and
ffmpeg then rejects with a stale NFS handle.

So this did not promote key, and it was not supposed to be able to. What it DID
buy is a measured negative: the tie-break is not cheaply automatable at this
quality level, so those clusters genuinely need the maintainer's ear rather than another
detector. If that is ever revisited, use a detector with a published GiantSteps
score above MIK's 74.60 and rekordbox's 79.55, not a stronger opinion from a
weaker estimator.

**5. BPM half/double is the largest single cluster.** 153 rows at exactly 2x or
0.5x, 34.1% of the 449 BPM disagreements but only 3.1% of the population. Kept
as one signature, not two: 2x and 0.5x are one phenomenon seen from either
side, and splitting them halves the apparent size of the real cluster.

**6. MIK has no duration column.** The nearest thing is
`MAX(ZENERGYSEGMENT.ZSTARTTIME + ZLENGTH)`, the analysed span, whose first
segment can start at -0.019 s. It agrees with rekordbox `Length` on 99.9% of
4,929 pairs, which is a useful diagnostic (it would catch a x1000 error or a
broken matcher) but is NOT an equivalence proof, so `duration` can never be
`passed` while that is the right-hand side.

**7. A naive seconds-to-milliseconds conversion would corrupt half the energy
series, and the source is fine.** `ZENERGYSEGMENT` has ZERO overlapping spans in
seconds across all 7,019 tracks. But rounding `start_s` and `length_s`
INDEPENDENTLY makes **3,545 of 7,019 tracks (50.5%)** overlap by up to 1 ms,
because `round(a) + round(b) != round(a + b)`. Converting BOUNDARIES instead
(`start_ms = round(start_s * 1000)`, `end_ms = round((start_s + length_s) *
1000)`, `length_ms = end_ms - start_ms`) leaves 0 overlapping. Any loader
writing `track_energy_segments` must do it the second way.

This finding also retired a check that could never fail: an earlier version
asserted the rounding residual stayed under 0.5 ms, which is true by
construction and proved nothing. The checks that gate the verdict now are the
ones that can fail: a span rounding away to zero length, and an overlap created
by the conversion itself.

**8. 81 energy segments start before 0 s** (minimum -0.019489 s), MIK's analysis
window offset. Not corruption: clamp to 0 on import and record the clamp. It is
also part of why the analysed span is not a container duration.

**9. Two findings that were themselves noise, fixed Tue 28 Jul 2026 on the
real live run.** Both were the suite reporting something FALSE about its own
evidence, which is worse than reporting nothing.

The cardinality collapse finding compared canonical distinct against RAW
distinct, so any column with one documented sentinel reported "the raw column
holds more than one notation": rekordbox `BPM` 1266 -> 1265, MIK `ZTEMPO`
4202 -> 4201, rekordbox `Length` 561 -> 560, and MIK `ZKEY` 25 -> 24. The last
one is the column we are most certain holds exactly ONE notation, so the
finding was contradicting the config's own measured note. A sentinel is the
ABSENCE of a value, not a second spelling of one, so it is now excluded from
the comparison. After the fix exactly one collapse finding remains across all
eight fields, and it is the real one (rekordbox key, 45 mapped spellings -> 24
canonical).

The verdict summary table printed a bare `96.9%` next to `rating`, because
rekordbox 0-5 matches MIK's all-zero column on every unrated track. The
per-field section said "artefact", but a bare percentage in a summary row is
what gets quoted. Any rate carried by an `untested_no_data` field now renders
as `96.9% ARTEFACT, see below`.

## Extending it to a new source

1. Add a reader to `sources.py` returning a flat row dataclass.
2. Declare each candidate column in `config.py` as a `SourceField` with its
   `kind` and its DECLARED `unit`, and record what you MEASURED in the `note`.
3. If the unit is new, register it in `normalisers.py` with its conversion
   factor and its legal input window. Do not guess a unit: an unknown unit is
   `unknown_db_family` or similar, and the correct verdict is UNTESTED.
4. Add sentinels only for values you have OBSERVED. An invented sentinel turns
   a genuinely unmapped value into `MISSING` and hides the bug.
5. Add fixture entries for tracks you can verify. Mark anything you cannot
   settle as `needs-maintainer` with an empty expectation rather than guessing.

## The rule, restated where it is easy to find

**No field feeds the precedence policy without a passing verdict.** A mapping
without a passing equivalence test is UNVERIFIED and must not reach
`docs/tag-unification.md` / `apps/tags/unify.py`, and `apps/mik/load.py` will
refuse to write it. Record the test, not just the result, so the next agent can
tell a re-measured disagreement from a regression.

As of Tue 28 Jul 2026 that rule blocks FOUR of the eight fields, including both
fields (`key`, `bpm`) where the two sources mostly agree. Mostly-agreeing is not
proof of equivalence, and the suite is doing its job when it says so. The four
that pass are all MIK-only, all on the weaker `single_source` basis, and all
100% incremental: nothing they write can contend with rekordbox.

Still genuinely needing the maintainer, and nothing else:

1. The SUSPECT key clusters. A local third opinion was tried and did not break
   them, and its 59.4% calibration says a cheap detector never will.
2. The two `needs-maintainer` fixture entries, `joy-sonny-fodera-deep-mix`
   (`mik.key_camelot`) and `beneath-the-veil-original-mix` (`mik.tempo`).
   Neither could be filled in: the audio for both is gone (both `file_path`
   values point at the dead `<repo>` home), and in both cases the two
   commercial tools already disagree with each other, so the unanimity bar could
   not have been met even with audio.
3. The BPM half/double cluster, which has had no third opinion at all: the
   estimator built here detects key, not tempo.

See also: `(private path)` (the consumer side: what actually landed
and what the gate blocked), `(private path)`,
`(private path)`,
`(private path)`,
`(private path)` section 4b.
