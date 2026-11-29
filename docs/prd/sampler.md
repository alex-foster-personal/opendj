# Sampler (PRD)

Status: Planned as of Tue 27 Oct 2026 (a spec and code exist only on a stale draft branch; nothing
on main). Area map: an internal file. Code on main: none beyond an inert pad-mode entry
in apps/webui/frontend/src/lib/components/rb/deck/PadModeMenu.contract.ts.
Requirements: none allocated on main; SAMP-01 to SAMP-10 exist only on branch
`claude/deck-button-diagram-wo7vps` (draft PR #3749); proposed: PRD-SAMPLER-01 to PRD-SAMPLER-08,
not yet allocated.

Correction to the brief and the inventory row. Both say nothing exists. Main has nothing a DJ can
use, but draft PR #3749 (open, conflicting, last updated Thu 1 Oct 2026) carries a full "Sampler
v1" spec (`the private lane plan for sampler-v1.md (not in the public mirror)` on that branch, SHA 1bd80fdf45) and an implementation. By the
legend that is Planned, not Missing.

## 1. Problem and user

A DJ wants to fire a short sound on the beat: a vocal stab, an air horn, a drum fill, a riser
under a transition. Today they must load the whole track onto a free deck, find the spot, and
start it by hand on the downbeat, which costs a deck and a few seconds they do not have. The agent
wants the same thing as one command: "play slot 3 on the next downbeat".

## 2. What the field ships

- Mixxx 2.5 samplers are "miniature decks" with waveform, track information and controls, and
  each can sync to a regular deck; decks cannot sync to samplers (Mixxx manual, User Interface,
  Samplers).
- VirtualDJ's sampler holds unlimited banks of up to 64 samples each, has a per-song bank and a
  recordings bank captured from the master, microphone or loop panel, a global trigger mode with
  per-group overrides, and a pad view of one to eight columns; controller pads map to bank slots
  (VirtualDJ manual, Sampler).
- Serato DJ Pro loads samples into a sampler bank playable during a set (Serato product page;
  the slot count was not confirmed from Serato's own manual).
- rekordbox 7 ships a sampler with sequencer features (capability index; detail not checked
  against the manual for this PRD).

Common core: slots in banks, a trigger mode (one-shot, hold, loop), quantized start, sync to the
master tempo, and pad mapping.

## 3. What Open DJ has today

On main:

- `PadModeMenu.contract.ts:23` lists `Sampler (not-built-yet)`; its tooltip says picking it
  changes nothing. That is the house rule for a control with no data source.
- `apps.shared.non_music.is_non_music` (LIBM-178) hides rekordbox Sampler files and sample genres
  from listings and AutoPlay. A future sampler can draw on exactly those rows.
- The building blocks: per-deck decoded PCM sharing, beat grids, quantized play, stem graphs and
  the mixer laws (`audio-engine.svelte.ts`, `stem-graph.ts`).

On draft PR #3749 only:

- A sample is a beat-anchored region of a library track plus the mixer vector it was captured
  with, not a new audio file; capture snaps to a downbeat of the existing grid and refuses with
  `SAMPLE_NO_GRID` when there is none (SAMP-01, SAMP-02).
- Four hidden voices on channels 5 to 8 join the master post-crossfader, never the cue bus; rate
  is master BPM over the region's grid BPM; a trigger waits for the master's next downbeat
  (SAMP-03, SAMP-04).
- 30 autosaved slots, a Samples library tab, an edge-of-screen slide-out player with hover
  preview scrub, and commands on the bus (SAMP-05 to SAMP-09).
- The same PR bundles five other features (stem crossfader lanes, bass swap, a 2D blender,
  transitions as evals, transition coverage) in about 23,000 added lines.

## 4. The gap and why it matters

A DJ cannot trigger anything on the beat without spending a deck. The branch that would fix it is
too large to review and conflicts with main, so it decays. The scope question is real: the branch
design (regions of library tracks, 30 slots) differs from the field's file-based banks, and that
choice should be made deliberately rather than by whichever PR lands.

## 5. Requirements

The smallest useful version is requirements 1 to 6.

1. PRD-SAMPLER-01: eight slots, each holding either a region of a library track or an imported
   audio file, playable from on-screen pads and from a controller pad.
2. PRD-SAMPLER-02: a trigger starts on the master's next beat or downbeat when quantize is on, and
   immediately when it is off; the start is sample-accurate on the rendered output.
3. PRD-SAMPLER-03: a region or a file with a known tempo plays at master tempo with key lock on;
   one with no grid plays at native speed and says so on the pad.
4. PRD-SAMPLER-04: trigger modes one-shot, hold and loop per slot.
5. PRD-SAMPLER-05 (agent parity): load, trigger, stop, set mode and set level are typed commands
   on the bus, visible in the AGENT-02 mirror as `sampler.voices`, and reachable from `opendj` and
   MCP.
6. PRD-SAMPLER-06 (fail fast): a slot whose source is missing or undecodable shows the reason and
   refuses to trigger; capture never invents a grid or falls back to tag BPM.
7. PRD-SAMPLER-07: banks of eight, saved with the session and switchable from the UI and a
   controller.
8. PRD-SAMPLER-08: sampler voices sum into the master post-crossfader and appear in a recording.

## 6. Non-goals

- A step sequencer or pattern recorder in the first version.
- Recording samples from the microphone or master.
- Per-sample effects beyond level and the channel filter.
- Bundling a factory sample pack.

## 7. Quality signal

- **Proxy (hygiene, mimicked from the reference products' quantized trigger):** start error of a
  quantized trigger against the master's grid on the rendered output, measured offline with
  `odj-audio render` or a page capture; target under 2 ms at p99.
- **Latency:** press-to-audible for an unquantized trigger inside the 16 ms
  `latency.input_to_applied_ms` ratchet in `ops/quality/baseline.json`.
- **Veto conditions:** any voice heard on the cue bus; a quantized trigger landing off the beat;
  a voice that keeps sounding after stop; decoded PCM for samples outside the shared preview
  budget the branch spec names.

## 8. Dependencies and sequencing

1. Decide the scope (section 9, decision 1).
2. Extract the sampler from #3749 into its own PR against current main, with SAMP ids moved onto
   main's `.planning/REQUIREMENTS.md`.
3. Controller pad mapping after `docs/prd/controllers-and-midi.md` requirement 1.
4. Banks and recording integration last.

## 9. Open decisions

1. **Regions of library tracks, files, or both?** Recommendation: both from the first version;
   regions are the branch's real differentiator (no bytes on disk, stems for free), files are what
   every DJ's existing sample pack is.
2. **Harvest #3749 or rebuild?** Recommendation: harvest the sampler alone into a new PR of
   reviewable size and close #3749 with a pointer; the other five features get their own PRs.
3. **How many voices?** Recommendation: four, as the branch proposes, with oldest-voice stealing;
   measure before raising it.

## 10. Sources

- Code on main: `apps/webui/frontend/src/lib/components/rb/deck/PadModeMenu.contract.ts`,
  `apps/shared/non_music.py`, `apps/webui/frontend/src/lib/rb/audio-engine.svelte.ts`.
- Branch: `the private lane plan for sampler-v1.md (not in the public mirror)` at SHA 1bd80fdf4524945d4275bb38bfcf4f3f3dbc0a8f (PR #3749, open
  draft, conflicting).
- Docs: an internal file,
  an internal file, `.planning/REQUIREMENTS.md`
  (LIBM-178), `ops/quality/baseline.json`.
- Mixxx manual, User Interface, Samplers: https://manual.mixxx.org/2.5/en/chapters/user_interface
- VirtualDJ manual, Sampler: https://virtualdj.com/manuals/virtualdj/interface/browser/sideview/sampler/
- Serato DJ Pro: https://serato.com/dj/pro
- rekordbox 7.2.18 manual: https://cdn.rekordbox.com/files/20260807093645/rekordbox7.2.18_manual_EN.pdf
