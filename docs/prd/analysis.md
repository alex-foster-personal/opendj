# Analysis (PRD)

Status: Partial as of Tue 27 Oct 2026. Area map: an internal file. Code: apps/analysis/, apps/analysis_beatgrid/, apps/analysis_key/, apps/analysis_waveform/, apps/analysis_structure/, apps/vocals/, apps/webui/server/rb_vendor_pkg/.
Requirements: NATIVE-01..04, NATIVE-06, NATIVE-07, NATIVE-10..12, NATIVE-14, NATIVE-16, NATIVE-19, NATIVE-21, NATIVE-25, BEATMAP-01..03, PARITY-01..03, PARITY-06, STANDALONE-02..07, STRUCT-01..06, GRIDFLAG-01..06, VOCALS-01..05; proposed: PRD-ANALYSIS-01..09, not yet allocated.

## 1. Problem and user

Every transition rests on the grid: quantize, beat loops, Beat Sync, bar counters and phrase readouts are only as good as the beats and downbeats underneath. The user either has years of rekordbox analysis and expects Open DJ to honor it, or arrives with plain audio files and expects the same standard without another app. Both need key, loudness, structure, waveform and vocals ready before loading a track, and both need to fix a wrong grid.

## 2. What the field ships

- rekordbox 7 analyzes grid, waveform, cues, key and BPM, and lets the DJ adjust the grid by hand (rekordbox feature overview).
- Traktor Pro 4 ships flexible beatgrids for tracks with tempo changes (Traktor Pro 4 page).
- Mixxx 2.5 analyzes BPM, beats and key, supports beatgrid adjustment and normalizes loudness with ReplayGain (Mixxx manual).
- Mixed In Key analyzes key and energy and exports cues (Mixed In Key page).

Grid editing is table stakes across the live DJ apps in the capability index.

## 3. What Open DJ has today

- rekordbox ANLZ is authoritative by default. Each lane resolves to `rbx` or `own`, and the built-in default is `rbx` (apps/analysis/selection.py:56); a persisted per-lane default exists, but beatgrid promotion to `own` is open (NATIVE-14). The per-lane toggle is on HTTP for every lane (apps/webui/server/routes/analysis_source.py), while the agent CLI covers beatgrid only (apps/opendj_cli/catalog.py:288; an internal file trap T5).
- Own beatgrid and downbeats ship (NATIVE-01, NATIVE-02, NATIVE-03, BEATMAP-01, BEATMAP-02): Beat This! through apps/analysis_beatgrid/beat_this_runner.py with a bar-phase lock (apps/analysis_beatgrid/bar_phase.py), merged into `/anlz` by apps/webui/server/rb_vendor_pkg/own_beatgrid_overlay.py.
- Measured against rekordbox's own grids (the private lane plan for beat-mapping-bench.md (not in the public mirror) 2161 gradable rows of 9986, split fixed and dynamic tempo):
  - Round 0, Wed 19 Aug 2026, fixed tempo, n=200: F-measure at +/-70 ms 0.857, raw offset p50 16.0 ms, p95 29.8 ms.
  - Round 1, Tue 8 Sep 2026, the shipped runner, fixed n=60: F 0.876, raw p50 16.5 ms, shift-corrected p50 5.0 ms, downbeat agreement 72.3 percent. Dynamic tempo, n=30: F 0.311.
  - Round 2, Thu 10 Sep 2026, against 998 human-annotated GTZAN clips: F 0.891, median offset -8.0 ms (our beat early).
  - Round 6 (BEATMAP-03): fixed-tempo downbeat agreement 73.8 percent over 193 gridded tracks, against an 85 percent target.
- Key: an own key lane ships (NATIVE-04; apps/analysis/backends/own_key.py, classical chroma per an internal file trap T4). This review found no documented accuracy figure for the own key lane against rekordbox. rekordbox and Mixed In Key agree on 96.05 percent of 4,913 comparable tracks, and that mapping is still UNTESTED by the equivalence gate (docs/cross-source-equivalence.md).
- Loudness: an EBU R128 lane (apps/analysis/backends/own_loudness.py) projects `loudness_lufs` and `loudness_dbtp`, selectable in smart lists (NATIVE-07; apps/shared/smartlists/schema.py:33). This review found no consumer that uses it for auto-gain.
- Structure: own sections with DJ labels fill phrases only where rekordbox PSSI is empty, with a source dropdown and a "Show sections" band (STRUCT-01..05; apps/analysis_structure/). Fast sections are open (STRUCT-06).
- Waveform: rekordbox PWV6/PWV7 tri-band, an own tri-band lane (NATIVE-06), and an ffmpeg mono decode for unmapped tracks (PARITY-03).
- Vocals: rekordbox PVDI covers 39 percent of .2EX files (3985 of 10146), a figure that tracks analyzer version, not vocal content (PARITY-TODO.md, "Known data notes"). Demucs-derived regions from `python -m apps.vocals` fill the rest and are served for tracks rekordbox does not hold (VOCALS-03, VOCALS-04). VOCALS-01 is partial.
- Analysis without ANLZ: a track with no rekordbox mapping is analyzed on import and gets an own grid on the deck (PARITY-06, NATIVE-01, NATIVE-25). Analysis fully ahead of use, every lane for every track before it is listed, is open (NATIVE-21).
- Beatgrid editing is missing. The deck's grid-adjust and grid-shift buttons are disabled with a planned explainer (apps/webui/frontend/src/lib/components/rb/Deck.svelte:479,482); the ledger node `beatgrid-editing` is `missing` (an internal file:1153).
- A grid-quality flag marks uneven grids in the deck and the track list (GRIDFLAG-01..06).

## 4. The gap and why it matters

1. No grid editing. When the analyzer is wrong, and on dynamic-tempo tracks it often is (F 0.311), the DJ has no correction, and quantize, loops and sync inherit the error.
2. The own grid is not promoted, so a rekordbox user's tracks never benefit from it, and a non-rekordbox user's downbeats miss the bar on roughly one fixed-tempo track in four.
3. Analysis is not guaranteed ahead of use (NATIVE-21).
4. Loudness is measured and unused, so level matching stays manual.
5. Own key accuracy is unmeasured against a named reference.

## 5. Requirements

1. PRD-ANALYSIS-01: A DJ can shift the grid by a sub-beat offset, move bar 1 by whole beats, and set BPM, from the deck and the track view. Edits write an own record with provenance (source `user`, time), never the rekordbox ANLZ file.
2. PRD-ANALYSIS-02: A user edit outranks every analyzer for that track and survives re-analysis, and the prior grid stays recoverable.
3. PRD-ANALYSIS-03: Every lane (beatgrid, key, loudness, waveform, vocals, structure) is produced at import and caught up by a standing drain (NATIVE-21), with per-lane done, missing and failed counts on one CLI command, one HTTP endpoint and one UI surface.
4. PRD-ANALYSIS-04: Fixed-tempo downbeat agreement with rekordbox reaches 85 percent before the beatgrid default is promoted (BEATMAP-03, NATIVE-14).
5. PRD-ANALYSIS-05: Own key accuracy is reported against rekordbox and Mixed In Key with MIREX weighted scoring, per bucket, with denominators (the NATIVE-04 rule).
6. PRD-ANALYSIS-06: Loudness feeds an opt-in gain-match target in the mixer, coordinated with mixer-eq-filter-crossfader.md.
7. PRD-ANALYSIS-07: Dynamic-tempo tracks get an explicit policy: a constant-region grid, a tempo map, or a named "no grid" status (NATIVE-16, NATIVE-19).
8. PRD-ANALYSIS-08 (agent-native parity): every grid edit, lane toggle and re-analyze has a typed dispatch or HTTP equivalent, and the CLI `analysis_source` verb covers every lane, not beatgrid only.
9. PRD-ANALYSIS-09 (fail fast): a failed or missing lane shows its named reason; no grid, key or waveform is ever invented, and grid controls go inert with the reason when there is no grid (NATIVE-01).

## 6. Non-goals

- Writing analysis back into rekordbox ANLZ files.
- Real-time on-load stem separation (stems.md).
- Genre classification as a tag; it stays a labeled guess (GENRE-02).
- Lyrics alignment (lyrics-and-karaoke.md).

## 7. Quality signal

Two layers.

- Hygiene, mimicked from rekordbox as the named reference: the beat-mapping bench KPIs (F at +/-70 ms, raw and shift-corrected offset p50 and p95, downbeat agreement), split fixed and dynamic, with named denominators. Loudness is checked against pyloudnorm within 0.1 LU (NATIVE-07). Key uses MIREX weighted scoring.
- Taste, calibrated against the maintainer's ratings: before promotion, a blind A/B on his own tracks where he marks which grid he would mix on (NATIVE-14). The bench proxy that best tracks his picks becomes the ratchet.

Veto conditions: fixed-tempo F below round 1's 0.876 on the same fixtures; downbeat agreement below 85 percent for a promotion; any grid painted where the lane failed; LUFS compared against RMS dB or a rekordbox column; any figure quoted without its denominator.

## 8. Dependencies and sequencing

1. Grid editing (PRD-ANALYSIS-01, 02) first: the escape hatch for every analyzer error. It shares the edit write path with hot cues (an internal file, `beatgrid-editing`).
2. Ahead-of-use analysis (NATIVE-21).
3. Downbeat work to 85 percent, then the blind A/B, then promotion.
4. Loudness gain match after the mixer PRD settles the gain stage.

## 9. Open decisions

1. When to promote the own beatgrid. Options: now for fixed-tempo tracks, or after BEATMAP-03 and the blind A/B. Recommendation: keep serving own only where rekordbox has no grid, as today, and promote globally only after both gates pass.
2. The scope of grid editing v1. Options: offset, bar-1 shift and BPM only, or also tempo-map markers. Recommendation: offset, bar shift and BPM first; markers after the dynamic-tempo policy is decided.
3. The dynamic-tempo default. Options: constant regions (NATIVE-19), the raw model grid, or no grid. Recommendation: constant regions by default, with the grid-quality flag shown when the fit is poor.

## 10. Sources

- Code and docs: apps/analysis/selection.py; apps/analysis/backends/; apps/analysis_beatgrid/; apps/opendj_cli/catalog.py; apps/shared/smartlists/schema.py; apps/webui/frontend/src/lib/components/rb/Deck.svelte; the private lane plan for beat-mapping-bench.md (not in the public mirror) an internal file docs/cross-source-equivalence.md; an internal file; PARITY-TODO.md; an internal file; .planning/REQUIREMENTS.md.
- rekordbox feature overview: https://rekordbox.com/en/feature/overview/
- Traktor Pro 4: https://www.native-instruments.com/en/products/traktor/dj-software/traktor-pro-4/
- Mixxx 2.5 manual: https://manual.mixxx.org/
- Mixed In Key: https://mixedinkey.com/mik10/
