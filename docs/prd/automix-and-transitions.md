# Automix and transitions (PRD)

Status: Partial as of Tue 27 Oct 2026. AutoPlay is shipped at rung 1 of the canon ladder; the
plan, executor and critic pieces are Planned and live on open branches, not on main. Area map:
(private path) and (private path). Code: apps/webui/frontend/src/lib/rb/auto-play*.ts,
apps/webui/frontend/src/lib/rb/agent-orders.ts, apps/dj_copilot, apps/audio-engine.
Requirements: PLAY-01 to PLAY-18, PLAY-20, PLAY-22, PLAY-23, PLAY-25, PLAY-27, PLAY-28 (no PLAY-19, 21, 24 or 26 exist), AI-01, AI-02, AI-05, AGENT-03, AGENT-04,
AGENT-20, TRANS-01, TRANS-02, NAE-04, NAE-06, SET-02; open on branches: AGENT-26 (#5858),
AGENT-28 (#5870); proposed: PRD-AUTOMIX-01 to PRD-AUTOMIX-09, not yet allocated.

## 1. Problem and user

Two users. A DJ who wants the next track brought in well while they talk to the room, and an
agent asked to "keep the energy up" for an hour. Today both get a track that starts beat-synced
about 16 seconds before the master ends, with no fade, no bass swap and no choice of mix point.
The canon design (`(private path)`, locked by the maintainer on Tue 6
Oct 2026) states the target: a good transition is a plan, not a fade.

## 2. What the field ships

- Mixxx 2.5 Auto DJ uses intro and outro cues; in its intro and outro modes the crossfade lasts
  the shorter of the two sections, and Full Track and Skip Silence use a fixed number of seconds
  (Mixxx manual, DJing with Mixxx, Auto DJ).
- djay Pro Automix AI finds start and end regions, chooses the fade length and a style
  (Neural Mix, Dissolve, Riser, Echo), and lets the user override length (Algoriddim, Using
  Automix).
- VirtualDJ Automix has a Smart mode that picks the mix point from the outro and intro and
  chooses crossfade or cut, plus fixed fade modes (VirtualDJ manual, Automix).
- rekordbox Automix uses phrase analysis, beat position, key and BPM (capability index; the
  rekordbox manual was not checked for this PRD).

No reference product documents a prompt that drives the transitions themselves.

## 3. What Open DJ has today

- **AutoPlay, rung 1.** `auto-play.ts` and `auto-play.svelte.ts` pick the next track by key and
  BPM and start it synced before the master ends; it never moves a fader. The PLAY family hardens
  it: a snapshot queue (PLAY-04, PLAY-05), one load per threshold pass (PLAY-10), downbeat-aligned
  AutoPlay Next loops (PLAY-11), no dead air after a stop (PLAY-25, PLAY-28), and agent read and
  set (AGENT-20). `auto-play-next.ts` does a hard cut with a low-EQ duck and a loop.
- **Ordering.** The PLAY IT solver (`apps/dj_copilot/solver.py`, a deterministic greedy beam
  weighting key 0.35, BPM 0.35, energy 0.25, artist 0.05) builds play orders against a `SetGoal`
  energy curve (`set_goal.py`, `energy_curve.py`), served at
  `POST /api/v1/play-it/{playlist_id}/solve` (`routes/play_it.py`). This is the Smart Reorder
  analogue; it orders tracks and says nothing about how to mix them.
- **Suggestion.** `POST /api/v1/copilot/suggest-next` (`routes/copilot.py`, AI-01, AI-02).
- **Orders with beat time.** AGENT-03 accepts single, sequence, parallel and ramp orders with
  beat, bar and phrase durations (AGENT-04). The page ramp moves only eq, fader, trim, filter and
  stem_gain (`agent-orders.ts:115-121`); crossfader and tempo are not rampable on main.
- **Offline render.** `odj-audio render --plan` renders a plan deterministically
  (`apps/audio-engine`, NAE-04) and reports which decks are heard when (NAE-06).
- **Blend classification.** TRANS-01 classifies a live dual-deck blend; SET-02 labels recorded
  transitions.

On open branches, not merged (state from `gh pr view`, Tue 27 Oct 2026):

- **#5822 `af--agent-dj-control`, open.** Adds `apps/autodj` (track profiles, mix windows, pair
  scoring, a style catalog, `TransitionPlan` validate and a deterministic proposer), 11 MCP tools
  and `opendj dj`, a page executor `agent-plan.ts`, and crossfader and tempo ramps. It leaves out
  `render_preview` and `log_transition_outcome` on purpose because the renderer cannot measure yet.
- **#5858** (mix score text form, AGENT-26) and **#5870** (record and replay a set, AGENT-28),
  both stacked on #5822, open and conflicting.
- **#3873**, draft: `apps/transition_score`, a v0 scorer of rendered transitions (beat alignment,
  loudness continuity, headroom with a clipping veto, low-end and key clash). Nothing calls it.
- **#7589 `af--transitions-research-20261027`, open:** the Tue 27 Oct 2026 research fan-out under
  the private transitions research folder (PR 7589, kept out of the public mirror), files `00-shared-research-base.md`,
  `01-volume-lane-transitions.md` to `09-effect-cut-transitions.md`,
  `10-quality-evaluation-and-tryer.md`, `11-mixxx-autodj-and-crossfader.md` to
  `14-mixxx-sync-key-and-stems.md`, `15-macro-quality-measure-and-rl-loop.md`,
  `16-ci-bundle-merges-brief.md`, `90-top-down-fable.md`, `GLOSSARY.md`, `README.md`, an HTML
  taxonomy brief and a PNG. Its contents are not summarized here.

I found no try-er (render candidates, show metrics, pick) on main or on these branches.

## 4. The gap and why it matters

AutoPlay never blends. The canon names the first gaps in order: no rampable crossfader or tempo,
no phrase labels from rekordbox PSSI, no persisted LUFS for gain matching, no echo out, no plan
type or executor. #5822 closes most of those on a branch, which has been open since early
October and conflicts with main. Until a plan can be rendered and scored, nothing can tell a good
blend from a train wreck, so there is no safe path to unattended mixing.

## 5. Requirements

1. PRD-AUTOMIX-01: AutoPlay blends over a phrase-aligned window with a bass swap by default
   instead of letting the outgoing track play out (canon order of work, step 1).
2. PRD-AUTOMIX-02: one `TransitionPlan` format in absolute bars, validated before it is
   scheduled; an invalid plan is refused with the rule it broke (runs past the end, two
   basslines, vocal overlap, tempo beyond the pitch window, control not rampable).
3. PRD-AUTOMIX-03 (agent parity): every transition the UI can start, preview, pick, amend or
   abort is the same call on the MCP server, `opendj dj` and the HTTP API; the UI holds no
   transition logic of its own.
4. PRD-AUTOMIX-04 (fail fast): a metric the renderer cannot measure reports `unknown` with a
   reason; a plan with an unknown veto metric is never marked safe.
5. PRD-AUTOMIX-05, the try-er: for a chosen pair, render the top three proposals offline, show
   each with its metrics and a listenable preview, and let the DJ or agent pick one; the pick and
   the rejected candidates are logged.
6. PRD-AUTOMIX-06: four styles first (cut, filter sweep, bass swap blend, long blend), then echo
   out and stem swap once FX and engine stems exist.
7. PRD-AUTOMIX-07: `amend_plan` supports hold, extend, finish now and abort while a plan runs.
8. PRD-AUTOMIX-08: unattended AutoDJ (plan, render, score, execute with no human pick) runs only
   behind a flag, default off, and never with a veto metric failing.
9. PRD-AUTOMIX-09: PLAY IT orders feed the proposer, so the order and the transitions share one
   goal curve.

## 6. Non-goals

- An LLM that turns knobs in real time; the planner submits plans at least a phrase ahead.
- Streaming-catalog automix.
- Learning from user overrides before the logging exists.

## 7. Quality signal

- **Proxy (taste):** the render metrics the canon names (beat alignment error in ms, bass overlap
  bars, vocal overlap bars, loudness dip or bump in dB, key clash during overlap, peak level),
  combined into one score whose weights are fitted to the maintainer's ratings of try-er candidates in fast
  blind A/B rounds, per the calibration rule in the quality-signal practice.
- **Reference prior (hygiene):** default blend lengths match real DJ practice, median overlap 70
  beats (p25 33, p75 130) from 31,793 transitions, cited in the canon doc.
- **Veto conditions:** two basslines overlapping more than one bar; vocal overlap unless the plan
  names an acapella; any silence over 250 ms at the handover; clipping on the master; a tempo
  jump beyond the pitch window. Thresholds are proposals until the maintainer ratifies them.

## 8. Dependencies and sequencing

1. Rebase and land #5822 (crossfader and tempo ramps, plans, executor, tools).
2. `render_preview` metrics, from #3873's scorer or a successor.
3. The try-er (PRD-AUTOMIX-05) and the calibration rounds.
4. FX (`docs/prd/effects.md`) and engine stems (`docs/prd/stems.md`) for echo out and stem swap.
5. Unattended mode last.

## 9. Open decisions

1. **Which engine executes plans live?** Recommendation, as the canon says: one plan format,
   rendered offline by Rust, executed by whichever engine is active.
2. **Does "do not add unattended AutoMix yet" still stand?**
   (`(private path):473`). Recommendation: keep it standing
   until the try-er has 50 rated pairs and the fitted score agrees with the maintainer's pick on most of
   them; then ship PRD-AUTOMIX-08 behind its flag.
3. **Land #5822 as one PR or split?** Recommendation: split the ramp extension out first; it is
   small and unblocks AutoPlay rung 2 on its own.

## 10. Sources

- Code: `apps/webui/frontend/src/lib/rb/auto-play.ts`, `auto-play.svelte.ts`, `auto-play-next.ts`,
  `agent-orders.ts`, `agent-duration.ts`, `apps/dj_copilot/solver.py`, `set_goal.py`,
  `energy_curve.py`, `apps/webui/server/routes/play_it.py`, `routes/copilot.py`,
  `apps/audio-engine/src/plan.rs`.
- Docs: `(private path)` (canon),
  `(private path)`,
  `(private path)`, `.planning/REQUIREMENTS.md`.
- PRs via `gh pr view`: #5822, #5858, #5870, #7589 open; #3873 open draft.
- Mixxx manual, DJing with Mixxx: https://manual.mixxx.org/2.5/en/chapters/djing_with_mixxx
- Algoriddim, Using Automix: https://help.algoriddim.com/user-manual/djay-pro-mac/mixing-basics/using-automix
- VirtualDJ manual, Automix: https://www.virtualdj.com/manuals/virtualdj/interface/browser/sideview/automix.html
