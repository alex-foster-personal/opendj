# Lyrics and karaoke (PRD)

Status: Partial as of Tue 27 Oct 2026. Line lyrics, word-level karaoke on the waveform and deck,
a Stage overlay and lyric search ship; word timings depend on stems plus alignment, and coverage
is partial. Area map: an internal file (lyrics has no dedicated map yet). Code:
apps/lyrics, apps/webui/server/routes/lyrics_words.py, routes/lyrics_search.py,
apps/webui/frontend/src/lib/lyrics, apps/webui/frontend/src/lib/components/lyrics.
Requirements: LYR-01 to LYR-08, LYR-10, LYR-12 to LYR-14, LYRICS-01 to LYRICS-14; open: LYR-09;
proposed: PRD-LYRICS-01 to PRD-LYRICS-08, not yet allocated.

## 1. Problem and user

A DJ reading the room wants to see where the vocal comes in and what it says, so they never stack
two vocals and can drop a hook on purpose. A karaoke host wants a full-screen stage view a singer
can follow. An agent planning a transition needs vocal activity and lines per bar. All three need
timings that are right, or visibly marked as unchecked.

## 2. What the field ships

- rekordbox shows lyrics synced to the playing track; the 6.0.0 lyric guide says it needs an
  internet connection and that full lyric functions need the Creative plan (rekordbox lyric
  function guide). The guide is from 2020; current plan gating is unconfirmed.
- VirtualDJ's Karaoke SideView manages a singer rotation with background music between singers
  and a venue display (VirtualDJ manual, Karaoke).
- djay and others show lyrics from streaming services; not verified for this PRD.

No reference product documents an alignment accuracy figure.

## 3. What Open DJ has today

- **Fetch sources.** `apps/lyrics/sources/` holds `lrclib.py`, `musixmatch.py`, `library.py` and
  `candidates.py`; ASR lines come from `apps/lyrics/asr_source.py` with Whisper hallucination
  filters (LYRICS-12, LYRICS-13). `python -m apps.lyrics fetch` gets line-synced lyrics for one
  track (LYRICS-01). Source order is editable on `/admin` (`routes/admin/LyricSourceOrder.svelte`);
  an internal decision record records the Musixmatch decision.
- **Storage.** Schema v10: `lyric_verdict` is a synced row in `state.db`; word timings are a
  `karaoke_words` artifact at an internal directory, pinned on every
  machine class and never streamed (an internal file, `apps/lyrics/store.py`,
  `apps/lyrics/karaoke_cache.py`). Lyrics ASR assets reach other machines through hub presigning
  (LYRICS-07, ADR-0062).
- **Pipeline.** `python -m apps.lyrics batch run|resume`, `jobs work`, `register-stems` and
  `stems push --missing` produce word timings from stems and alignment (LYR-02); a library-scale
  verdict backfill derives vocal coverage from stem bundles (LYR-06).
- **Serving and UI.** `GET /api/v1/tracks/{stable_id}/lyrics/words` serves words and lines
  (LYR-03); the waveform shows a line lane (LYRICS-05) or a word lane behind the
  `lyrics_waveform_overlay` pref; the deck shows a lyric strip under the hot-cue bank (LYR-07,
  LYR-14) that never drops a word (LYR-10); `StageOverlay.svelte` is the karaoke stage, opened
  from the LYR hover menu (LYR-12); the library Lyrics column marks unchecked lyrics with a
  pending dot (LYR-13). Lyric search runs over a checkpointed background index (LYRICS-02 to
  LYRICS-04).
- **Alignment score.** LYR-01 defines a versioned scorer: median absolute onset error, share of
  onsets within 300 ms, and catastrophe rate (onsets over 2.0 s off), with Ship-tier thresholds
  of 0.15 s, 0.90 and 0.03. The spec and measured rounds are in `the private lane plan for karaoke-lyrics-alignment.md (not in the public mirror)`
  and `the private lane plan for lyrics-over-waveforms-spike-spec.md (not in the public mirror)`; PR #525 brought them to main on Mon 31 Aug 2026.

## 4. The gap and why it matters

1. **Word timings need stems.** A track without a stem bundle gets lines at best; coverage of
   word-level karaoke is bounded by stem coverage. Quote it against `present` tracks only and
   re-measure; it was not measured for this PRD.
2. **The layout requirement LYR-09** (two alternating rows over the main waveform, no overlap) is
   open on a branch.
3. **Agent access to vocal activity per bar** is not on the shipped MCP; the canon AutoDJ doc
   names it as a `get_track_profile` gap, and #5822 adds it on a branch.
4. **Rights.** Displaying fetched lyrics in a public build needs a recorded position per source.

## 5. Requirements

1. PRD-LYRICS-01: every displayed word or line states its source and whether it is aligned,
   ASR-derived or fetched-only, on hover and in the API.
2. PRD-LYRICS-02 (agent parity): fetch, align, triage, override, purge, the stage and the overlay
   prefs are routes and `python -m apps.lyrics` commands with the same arguments; the shipped
   `opendj` CLI and MCP can read lines, words and vocal activity per bar for any track.
3. PRD-LYRICS-03 (fail fast): a track with no lyrics says "no lyrics found" or "not checked",
   never an empty lane that reads as an instrumental; an artifact missing behind a verdict row is
   a 404 naming which (as LYR-03 already requires).
4. PRD-LYRICS-04: the alignment scorer runs on every aligner change against the committed fixture
   set, and the Ship-tier thresholds gate it.
5. PRD-LYRICS-05: lyrics over the main waveform never overlap at deck zoom (closes LYR-09).
6. PRD-LYRICS-06: the stage view supports a second screen and a singer queue.
7. PRD-LYRICS-07: coverage is reported as tracks with aligned words, lines only, and none, over
   `present` tracks.
8. PRD-LYRICS-08: lyric display never adds per-frame allocation on the performance path; flag in
   an internal file if it does.

## 6. Non-goals

- Karaoke video files (CDG and the like) and video output.
- Writing or editing lyrics text by hand beyond the existing override.
- Lyric translation.
- Pitch scoring of a singer.

## 7. Quality signal

- **Proxy (hygiene with a taste check):** the LYR-01 scorer, medae under 0.15 s, pco_300ms at or
  above 0.90, catastrophe rate at or below 0.03 on the committed fixture set. The signal
  definition was put to the maintainer for a read before the spike (gap list, item 4); treat the thresholds
  as calibrated only once that read is recorded.
- **Veto conditions:** any word shown more than 2 s from where it is sung on a fixture track; a
  phantom tail word after the last sung line (LYR-08's rule); a lyric lane hiding with no visible
  cue while LYR is on; a lyric source used in a public build without a recorded rights position.

## 8. Dependencies and sequencing

1. Stem coverage (`docs/prd/stems.md`) bounds word-level coverage.
2. LYR-09 layout.
3. Agent read of vocal activity per bar, with #5822.
4. Rights position per source before the public mirror carries lyrics.

## 9. Open decisions

1. **Line-level first for tracks with no stems?** Recommendation: yes; show fetched lines with
   their source and the pending dot, and queue word alignment behind stems.
2. **Which sources ship in the public build?** Recommendation: LRCLIB and the user's own embedded
   tags by default; any licensed source opt-in and gated on its terms.
3. **Stage view scope: karaoke host features or DJ display only?** Recommendation: DJ display plus
   a second-screen stage now; singer rotation only if a karaoke user asks.

## 10. Sources

- Code: `apps/lyrics/sources/`, `apps/lyrics/asr_source.py`, `apps/lyrics/store.py`,
  `apps/lyrics/karaoke_cache.py`, `apps/lyrics/metrics.py`,
  `apps/webui/server/routes/lyrics_words.py`, `routes/lyrics_search.py`,
  `apps/webui/frontend/src/lib/components/lyrics/StageOverlay.svelte`,
  `apps/webui/frontend/src/lib/rb/lyrics/deck-lyric-fit.ts`,
  `apps/webui/frontend/src/routes/admin/LyricSourceOrder.svelte`.
- Docs: an internal file, `the private lane plan for karaoke-lyrics-alignment.md (not in the public mirror)`,
  `the private lane plan for lyrics-over-waveforms-spike-spec.md (not in the public mirror)`, `the private lane plan for karaoke-lyrics-operational-plan.md (not in the public mirror)`,
  an internal decision record,
  an internal decision record,
  an internal file, `.planning/REQUIREMENTS.md`.
- PRs via `gh pr view`: #525 merged Mon 31 Aug 2026; #5822 open.
- rekordbox 6.0.0 lyric function guide:
  https://cdn.rekordbox.com/files/20200324114337/rekordbox6.0.0_lyric_function_operation_guide_EN.pdf
- VirtualDJ manual, Karaoke: https://virtualdj.com/manuals/virtualdj/interface/browser/sideview/karaoke.html
