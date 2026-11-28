# Product requirement documents (PRDs)

Started Tue 27 Oct 2026 at the maintainer's request: one PRD per core DJ feature, written first for the
features Open DJ is missing or trails the reference products in. The capability index
(`(private path)`) and the gap list
(`(private path)`, Mon 31 Aug 2026) are the inventory these PRDs start from;
`.planning/REQUIREMENTS.md` holds the requirement ids a PRD must cite or propose; `PARITY-TODO.md`
is the live board for what is shipped, partial or missing.

A PRD states the problem, what the field ships, what Open DJ has today with file pointers, the gap,
numbered requirements, non-goals, the quality signal, dependencies, and the open decisions. It does
not design the solution: that is a design doc (`(private path)/`) or an ADR (`(private path)/`).

Read these first: [Performance rig](performance-rig.md), [Library browser and track
table](library-browser-and-track-table.md), [Mixer](mixer-eq-filter-crossfader.md),
[Automix and transitions](automix-and-transitions.md) and [CloudSync](cloudsync.md).

Run it in five minutes: follow "Build from source" in the root
[README](../../README.md#build-from-source) (`just webui-ports-claim`, then `just webui-backend`
and `just webui-frontend`), then open `/performance` on the address `just webui-ports` prints.

## Where documents live

| Location | What it holds |
| --- | --- |
| `docs/prd/` | What and why, one PRD per product area (this set) |
| `(private path)/` | How, per feature |
| `specs` | Workstream specs; some are historical |
| `.planning/REQUIREMENTS.md` | The requirement ids CI checks |

When they disagree, the precedence is: the code, then `.planning/REQUIREMENTS.md`, then the PRD,
then the design doc, then the spec.

## Status legend

Taken from the capability index on the date of writing and re-checked against the code. Every
status below uses one of these six values; a row that needs nuance adds a parenthetical or names
a second value for a second part of the area, never a new value:

| Status | Meaning |
| --- | --- |
| Parity | Open DJ has it, at the level a working DJ expects from the reference products |
| Partial | Shipped and reachable, with a named gap |
| Planned | Code or a spec exists off the performance path; nothing a DJ can use yet |
| Missing | Nothing on main, nothing on a branch |
| Different by design | Open DJ deliberately does it another way; the PRD says why and what parity would cost |
| Out of scope | A decision not to build, with the reason and the revisit trigger |

## Inventory

| # | PRD | Status (Tue 27 Oct 2026) | Why it is in the first batch |
| --- | --- | --- | --- |
| 1 | [Performance rig](performance-rig.md) | Partial; LATENCY-01 (30 ms audible) is not shown on real hardware, the Web Audio phase lock pauses in a hidden tab, Beat Sync different by design | the core surface; records the BAR sync decision |
| 2 | [Hot cues and loops](hot-cues-and-loops.md) | Partial; loop roll missing, slip built for loops only | reference products all ship slip or flux and loop rolls |
| 3 | [Mixer: EQ, filter, crossfader, gain](mixer-eq-filter-crossfader.md) | Partial; no isolator kill (full-left LOW cuts 26 dB), no auto-gain; headphone cue built but unproven in the packaged app | the bass swap and loudness hygiene depend on it |
| 4 | [Effects](effects.md) | Planned (color and beat FX on open branches; on main only the channel FILTER) | color FX sit on open branches; transitions need an echo out |
| 5 | [Key lock and key sync](key-lock-and-key-sync.md) | Parity for key lock; key sync partial and never heard on real tracks; key confidence computed but not shown | harmonic mixing and the MIK-style pitch shift |
| 6 | [Library import and migration](library-import-and-migration.md) | Partial; playlist write-back is built but switched off in installed builds (INSTALL-13) | the switching cost for a working DJ |
| 7 | [Analysis](analysis.md) | Partial; no beatgrid editing, no fallback without ANLZ | every transition metric rests on the grid |
| 8 | [Smart playlists and bulk library operations](smart-playlists-and-bulk-ops.md) | Partial; smart lists, the Missing Tracks folder, a watch folder and five of six bulk operations ship in limited form (bulk edit stops at 100 tracks, no undo) | the bulk operations a library of thousands needs |
| 9 | [Streaming catalogs](streaming-catalogues.md) | Out of scope for playback (ToS and DRM); Partial for cataloging | the ToS line must be explicit and visible in the product |
| 10 | [CloudSync](cloudsync.md) | Different by design; paid feature | the first paid feature and the multi-device story |
| 11 | [Stems](stems.md) | Partial; mute, solo and gain ship, per-stem effects and stem swaps in planned transitions missing | the differentiator the reference products now also ship |
| 12 | [Automix and transitions](automix-and-transitions.md) | Partial; AutoPlay ships at rung 1 of the canon ladder, transition plans and the try-er are Planned | the try-er and unattended AutoDJ |
| 13 | [Recording and broadcast](recording-and-broadcast.md) | Partial; recording router mounted since Thu 30 Jul 2026, no broadcast, and the CLI and MCP cannot reach its /api/sets path | table stakes every reference product has |
| 14 | [Sampler](sampler.md) | Planned; a full sampler sits in draft PR #3749 (about 23,000 lines, stale since Thu 1 Oct 2026), nothing on main | scope must be decided before that draft is revived |
| 15 | [Controllers and MIDI](controllers-and-midi.md) | Partial; fixed device maps, no mapping UI | hardware is in scope since Sat 15 Aug 2026 |
| 16 | [Lyrics and karaoke](lyrics-and-karaoke.md) | Partial | shipped karaoke surface; lyrics over waveforms pre-spike |
| 17 | [Agent-native automation](agent-native-automation.md) | Different by design | the load-bearing constraint no reference product has |
| 18 | [Desktop shell and distribution](desktop-shell-and-distribution.md) | Partial; signing, auto-update and Sentry shipped; the Electron cutover, native crash reporting, Windows and mobile open | the product cannot reach a stranger's machine yet |
| 19 | [Library browser and track table](library-browser-and-track-table.md) | Partial; no column chooser or reorder, multi-pane unproven, 10k-track listing budget (LIBM-120) open, playlist-tree reorder (LIBTREE) open | the most-used surface; every other workflow starts from a selected track |

Not in this batch, by decision recorded in the capability index: DVS and timecode (out of scope
in the current rig), video and VJ (out of scope). A later batch may add a PRD for each if the
decision changes.

## Template

Every PRD uses these ten sections in this order, with the same headings, so they can be compared
and converged. Keep one between 800 and 1,400 words. American spelling; dates carry the weekday;
never the characters U+2013 or U+2014; no real home directories, mailboxes or private addresses;
file pointers for every claim about the code; public manuals and vendor pages for every claim about
a competitor.

```
# <Feature> (PRD)

Status: <legend value> as of <Day DD Mon YYYY>. Area map: (private path)/<area>.md. Code: apps/<...>.
Requirements: <existing REQ ids>; proposed: <PRD-<feature>-NN, not yet allocated>.

## 1. Problem and user
## 2. What the field ships
## 3. What Open DJ has today
## 4. The gap and why it matters
## 5. Requirements
## 6. Non-goals
## 7. Quality signal
## 8. Dependencies and sequencing
## 9. Open decisions
## 10. Sources
```

Rules that apply to every PRD here:

- Section 5 always carries an agent-native parity requirement (every UI action has a typed
  dispatch or API equivalent) and a fail-fast requirement (no inert controls, no invented data).
- Section 7 names the measurable proxy for "good", says whether it is calibrated against the maintainer's
  ratings (taste) or mimicked from a named reference (hygiene), and gives the veto conditions.
  A PRD without one is incomplete.
- Section 9 holds at most three decisions, each with a recommendation, so the maintainer reads a choice,
  not a survey.
- Competitor claims cite public manuals or vendor pages, never private research.
