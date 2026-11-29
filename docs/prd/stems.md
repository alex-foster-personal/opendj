# Stems (PRD)

Status: Partial as of Tue 27 Oct 2026. Precomputed bundles, deck playback and mute, solo and gain
are shipped; per-stem FX, stem swaps inside transitions and on-load separation are missing. Area
map: an internal file. Code: apps/stems, apps/vocals, apps/webui/server/routes/stems.py,
apps/webui/frontend/src/lib/rb/stem-graph.ts.
Requirements: STEM-01, STEM-02, STEM-09 to STEM-51, STEM-54, STEM-63, CTRL-05, INSTALL-27,
INSTALL-31, INSTALL-32, VOCALS-01 to VOCALS-05; open: STEM-03, STEM-52; proposed: PRD-STEMS-01 to
PRD-STEMS-08, not yet allocated.

Correction to the inventory row: the README lists stem interaction as planned. The code ships
mute, solo, gain and an EQ mode on the shared command bus (section 3). What is missing is FX per
stem and stems inside a planned transition.

## 1. Problem and user

A working DJ uses stems to take the vocal out of one track, lay an acapella over another, or swap
basslines without an EQ kill that also guts the kick. The user is a DJ on `/performance` with two
to four decks loaded, and the agent driving the same rig through the command bus. Both need a stem
control to do exactly what it says, on every deck, without a pause to separate the track first.

## 2. What the field ships

- rekordbox 7 offers three or four stem layouts (vocal, instrumental, bass, drums), mute and solo
  per stem, a Stem ISO mixer and Stem FX (rekordbox STEMS FAQ).
- Serato DJ Pro 3 isolates vocals, melody, bass and drums, and adds stem pad FX such as echo and
  breaker in DJ Pro only (Serato Stems page, Stems Overview support article).
- VirtualDJ ships real-time Stems 2.0 with stem pads, mute and solo and per-stem FX (VirtualDJ
  feature set, Stems pads manual).
- djay Pro Neural Mix separates beats, instruments and vocals and exposes per-stem filter, EQ and
  crossfaders; its Automix uses stem swaps (Algoriddim Neural Mix MIDI guide).

Every reference product separates in real time or on load. None documents how it refuses a
control its layout cannot drive.

## 3. What Open DJ has today

- **Offline separation.** `python -m apps.stems` scan, trickle and one (`apps/stems/cli.py`)
  invoke the PEP 723 worker `scripts/stem_bundle_worker.py` so torch and demucs never enter the
  repo environment. Bundles land at an internal directory with a validated manifest
  (`apps/stems/artifacts.py`).
- **The Modal farm and tiers.** `apps/stems/tiers.py` is the one file for the LOCAL, S, M and L
  ladder; S is recorded as not applicable (0.7 s saved on a 4-minute track). Routing between
  Modal and local is `apps/stems/routing.py`; the shipped app talks to a credential relay, not
  Modal (`apps/stems/relay/client.py`). The installed app hides Modal tiers and keeps LOCAL
  (INSTALL-31, INSTALL-32); producing stems from the installed app is still open (STEM-52).
- **Cloud hydration.** A published R2 index lets a machine fetch bundles another machine made,
  with disk-aware eviction that never evicts a loaded bundle (STEM-09 to STEM-43, ADR-0024,
  ADR-0051).
- **Two layouts, no fake controls.** `stem-graph.ts` decodes four Demucs parts (`demucs4`) or two
  RoFormer parts (`roformer2`), refuses misaligned parts, and declares per layout which controls
  it can drive. `roformer2` deliberately omits DRUMS: its instrumental part already contains the
  drums, so a DRUMS button could only do nothing (`STEM_LAYOUT_CONTROLS`).
- **Interaction on the bus.** `performance-ipc.svelte.ts` carries `stem_mute`, `stem_solo` (with
  an atomic `exclusive` flag), `stem_gain`, `stem_eq_mode` and `stem_load`. CTRL-05 and
  an internal decision record add independent bass
  and other controls under the instrumental group, which the Mixtour Pro Neural Mix pads use.
- **Visible state.** The deck stem row names what stems are doing (STEM-44 to STEM-48,
  `stem-status.ts`); a failed load is a named error with a retry, never an inert button
  (STEM-46). Stem waveforms render in `components/rb/wave/StemWaveStack.svelte`.
- **Vocal cache.** `python -m apps.vocals from-stems` derives vocal regions from bundles on CPU
  (`apps/vocals/from_stems.py`), which feeds lyrics coverage and the library vocal bars.

## 4. The gap and why it matters

1. **No FX per stem.** This review found no stem FX command in the IPC union or the Rust engine
   (`apps/audio-engine/src`). Echo on the vocal stem is the move DJs reach for most.
2. **No stems inside a planned transition.** The page ramp accepts `stem_gain`
   (`agent-orders.ts:115-121`), but the Rust engine that renders plans offline lacks stems
   (canon AutoDJ doc, "Verify and learn"), so a stem swap cannot be scored before it plays.
3. **Separation is ahead of time only.** A track without a bundle has no stems until a job runs;
   competitors separate on load. `apps/stems/live_capability.py` benchmarks the installed
   machine but nothing yet separates on load from that record.
4. **Coverage is partial.** Bundles exist for part of the library; quote coverage against
   `present` tracks only (HONEST DENOMINATORS), and re-measure with `python -m apps.stems scan`
   rather than citing a figure here.
5. **Quality choice is stalled.** The RoFormer arm measured a median gain well above the 0.2 dB
   audibility bar (`PARITY-TODO.md`, RoFormer spike line), and is waiting on an ear-check.

## 5. Requirements

1. PRD-STEMS-01: every stem control a deck shows is one the loaded layout can drive; a control the
   layout cannot drive is absent or visibly unavailable with a tooltip, never live and silent.
2. PRD-STEMS-02 (agent parity): every stem action in the UI (mute, solo, gain, EQ mode, load,
   retry, FX) exists as a typed command on `dispatchPerformanceCommand` and in the AGENT-02
   mirror, reachable from `opendj` and the MCP `command` tool.
3. PRD-STEMS-03 (fail fast): a bundle with misaligned, truncated or mismatched parts is refused at
   load with a named error; no partial set ever plays as if complete.
4. PRD-STEMS-04: echo and filter per stem, beat-synced, on any `demucs4` branch and the
   `roformer2` vocal part, with the same command shape as the channel FX.
5. PRD-STEMS-05: a `stem_swap` transition style executes from a plan and renders offline with the
   same result as the live engine, so it can be scored before it plays.
6. PRD-STEMS-06: the installed app can produce stems locally with no repo checkout (closes
   STEM-52).
7. PRD-STEMS-07: a track loaded with no bundle states how stems can be had (local job, cloud
   fetch, or not on this machine), with an estimate from the engine, never a blank row.
8. PRD-STEMS-08: stem coverage is reported per library as bundles over `present` tracks, by layout.

## 6. Non-goals

- Real-time on-load separation in this PRD; it is a separate decision (section 9).
- Note-level editing or remixing in the RipX style.
- Uploading a user's library to a third-party separation service.
- More than four parts per bundle.

## 7. Quality signal

- **Separation quality (taste):** the dB measure the stems program already uses, with the 0.2 dB
  audibility bar, calibrated against the maintainer's blind A/B ear-checks of rendered pairs on the
  library's own material. A model change ships only when it beats the incumbent by more than the
  bar on the electronic arm and the maintainer's A/B agrees.
- **Interaction latency (hygiene):** `press_to_apply_ms` for stem mute against the
  `latency.input_to_applied_ms` ratchet of 16 ms in `ops/quality/baseline.json` (LATENCY-03).
- **Veto conditions:** any control that changes nothing audible; any audible click on mute or
  solo; any bundle that loads with a part missing; per-deck PCM growth above the
  an internal file budget without a measured flag row.

## 8. Dependencies and sequencing

1. The RoFormer ear-check decides the default model for the vocal arm.
2. The FX DSP from `docs/prd/effects.md` lands before PRD-STEMS-04.
3. Stems in the Rust engine (ADR-NEW-rust-audio-engine-process, plan 20-04) precede
   PRD-STEMS-05.
4. STEM-52 precedes PRD-STEMS-06 and 07. Draft PR #3749 (conflicting, untouched since Thu 1 Oct
   2026) carries stem crossfader lanes and a bass swap worth harvesting.

## 9. Open decisions

1. **On-load separation or ahead-of-time only?** Recommendation: ahead of time plus cloud
   hydration for v1.1; revisit on-load once the live-capability record shows a class of machines
   that can separate a track inside its load budget.
2. **Default vocal model: Demucs or RoFormer?** Recommendation: RoFormer for the vocal arm if the
   ear-check agrees, Demucs kept for the four-part layout.
3. **Which engine owns stem FX?** Recommendation: build the FX once in the Rust engine and mirror
   the parameter laws in Web Audio, as the mixer laws already are.

## 10. Sources

- Code: `apps/stems/cli.py`, `apps/stems/tiers.py`, `apps/stems/routing.py`,
  `apps/stems/relay/client.py`, `apps/stems/live_capability.py`, `apps/stems/artifacts.py`,
  `apps/vocals/from_stems.py`, `apps/webui/frontend/src/lib/rb/stem-graph.ts`,
  `apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts`,
  `apps/webui/frontend/src/lib/rb/agent-orders.ts`, `scripts/stem_bundle_worker.py`.
- Docs: an internal file, `PARITY-TODO.md`, an internal file,
  an internal file, an internal file,
  an internal decision record,
  an internal decision record,
  an internal decision record, `.planning/REQUIREMENTS.md`.
- PR state via `gh pr view`: #3749 open draft, conflicting.
- rekordbox STEMS FAQ: https://rekordbox.com/en/support/faq/rekordbox7/
- Serato Stems: https://serato.com/dj/pro/stems and
  https://support.serato.com/hc/en-us/articles/5700968326927-Stems-Overview
- VirtualDJ features: https://virtualdj.com/products/virtualdj/features.html and Stems pads:
  https://virtualdj.com/manuals/virtualdj/interface/decks/decksadvanced/pads.html
- djay Neural Mix MIDI guide: https://help.algoriddim.com/topic/hardware/midi-map-neural-mix
