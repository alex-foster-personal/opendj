# Controllers and MIDI (PRD)

Status: Partial as of Tue 27 Oct 2026. Five fixed device maps, three MIDI transports and a backend
for installed maps ship; there is no in-app mapping UI or guided MIDI learn. Area map:
an internal file. Code: apps/webui/frontend/src/lib/rb/midi,
apps/webui/server/routes/midi_maps.py, apps/desktop/src-tauri/src/midi.rs, apps/audio-engine.
Requirements: AGENT-01, CTRL-01, CTRL-02, CTRL-04, CTRL-05, CTRL-06, CTRL-07, NAE-17,
ELECTRON-06, ELECTRON-22; proposed: PRD-CTRL-01 to PRD-CTRL-08, not yet allocated.

Scope note: `PARITY-TODO.md` reversed the old exclusion on Sat 15 Aug 2026. Controllers are in
scope, secondary to on-screen parity.

## 1. Problem and user

A DJ plugs in a controller and expects the jog wheels, faders, pads and LEDs to work at once. If
the controller is not one the app knows, they expect to map it themselves in a few minutes,
ideally by touching a control and saying what it does. The agent needs to see the same controller
events on the command bus and to install or check a map without a code change.

## 2. What the field ships

- Mixxx 2.5 bundles mappings split into Mixxx Certified and Community Supported, loaded from a
  drop-down, plus a Controller Wizard and MIDI scripting for custom maps (Mixxx manual,
  Controlling Mixxx).
- djay Pro states 100-plus controller mappings and MIDI Learn (capability index).
- VirtualDJ ships native mappings and editable mappings (VirtualDJ feature set).
- rekordbox and Serato support their certified hardware lists (capability index).

The bar is: known devices work on plug-in, unknown devices can be learned in the app.

## 3. What Open DJ has today

- **Mapping contract.** `midi/midi-types.ts` defines `DeviceMap` (vendor, `nameMatch`, bindings,
  LEDs, hints) and the `MidiAction` union. Every controller event dispatches through the single
  command bus (AGENT-01, `midi-dispatch.test.mjs`), so a pad press and a UI click share command
  ids in the history.
- **Shipped maps.** `midi/maps/index.ts` registers five: Pioneer DDJ-FLX10, DDJ-400 and DDJ-FLX4,
  Reloop Mixtour and Reloop Mixtour Pro. The gap list of Mon 31 Aug 2026 named three; FLX4
  (CTRL-01) and Mixtour Pro were added since.
- **Transports.** Web MIDI in Chrome and Electron (`webmidi.svelte.ts`; Electron grants `midi` to
  loopback pages only, ELECTRON-06). A CoreMIDI bridge for the Tauri WKWebView, which has no Web
  MIDI (`apps/desktop/src-tauri/src/midi.rs`, added by commit 4b4404fab1; decision
  an internal decision record, status proposed). The
  Rust engine can also read MIDI itself with the page's maps exported to JSON (NAE-17,
  an internal decision record).
- **Installed maps.** `routes/midi_maps.py` serves GET, PUT and DELETE on `/api/v1/midi/maps` and
  a catalog search at `/api/v1/midi/catalog`, with per-binding provenance (`vendor-pdf`, `mixxx`,
  `learned`, `hand`). `midi/installed-maps.ts` registers them atomically and lets an installed map
  shadow its builtin twin. LED, meter and init feedback is not carried in installed documents yet.
- **Learn log.** `MidiPanel.svelte` and `midi/MidiLearnLog*.svelte` show every inbound message,
  mapped or not; an unknown device gets a "no map, learn log only" chip and a dead end
  (`the private lane plan for controller-onboarding.md (not in the public mirror)` section 2).
- **Hardware probe.** `tools/controller-probe/capture.py` sniffs CoreMIDI and diffs against an
  expected map (CTRL-02).
- **Evidence.** One per-device acceptance record exists,
  an internal file; CTRL-01 records an FLX4 hardware round on
  Fri 18 Sep 2026. The DDJ-400 stack is unfinished: #508 merged, #509 (CH CUE and meters) and
  #513 (route through the dispatcher) open, #512 closed.

## 4. The gap and why it matters

1. **No mapping UI and no guided learn.** The design (`the private lane plan for controller-onboarding.md (not in the public mirror)`, status
   DESIGN, Sat 29 Aug 2026) chose both a catalog match and an action-driven learn wizard. The
   backend half exists; this review found no frontend caller of `PUT /api/v1/midi/maps`. A DJ with an
   unsupported controller still needs an agent to write TypeScript.
2. **Hardware acceptance is thin.** Five maps, one acceptance record. A map that passes unit tests
   against a fake port is not proof the hardware works.
3. **Three transports.** Web MIDI, the Tauri bridge and the engine reader each need the same map
   behavior; the Electron cutover would retire the bridge.
4. **Feedback is builtin-only.** Installed maps cannot drive LEDs or meters yet.

## 5. Requirements

1. PRD-CTRL-01: a DJ can map an unknown controller in the app: pick a catalog match if one exists,
   then learn the remaining actions by touching each control, verify, and save, with no rebuild.
2. PRD-CTRL-02 (agent parity): every step of the wizard (list devices, read the learn stream,
   propose a binding, save, delete, verify) is an HTTP route and an `opendj` verb; the UI holds no
   mapping logic the routes lack.
3. PRD-CTRL-03 (fail fast): an unmapped or unknown message is logged and runs no command; a map
   the runtime cannot accept is refused at PUT with the binding named; a controller whose map
   fails to register shows that on its device row.
4. PRD-CTRL-04: installed maps carry LED, meter and init feedback as an additive optional field.
5. PRD-CTRL-05: each shipped map has a dated per-device acceptance record listing every binding as
   verified on hardware, unverified, or out of scope, captured with the controller probe.
6. PRD-CTRL-06: the same map behaves identically on every transport; a regenerated export is
   checked against the TypeScript registry (extends `midi-maps-export.test.mjs`).
7. PRD-CTRL-07: soft takeover for absolute controls, so a fader that disagrees with the engine
   does not jump the value (builds on `takeover-policy.ts`).
8. PRD-CTRL-08: a map learned on one machine can be exported and imported as a JSON document.

## 6. Non-goals

- HID controllers and DVS or timecode (out of scope per the capability index).
- A scripting language for maps in the first version.
- Certifying third-party maps as supported without a hardware record.

## 7. Quality signal

- **Coverage (hygiene, mimicked from the vendor MIDI message list):** per device, bindings
  verified on hardware over bindings in the vendor's published list for the in-scope sections.
  Mixtour Pro's record is the reference.
- **Latency:** press-to-applied for a controller fader or play press inside the 16 ms
  `latency.input_to_applied_ms` ratchet (`ops/quality/baseline.json`).
- **Learn time:** minutes for a DJ to map transport, mixer and hot cues on an unknown two-deck
  controller; target under ten, measured with a persona run.
- **Veto conditions:** an unmapped message that runs a command; an LED that disagrees with engine
  state; a value jump on takeover; a map change that reaches one transport and not another.

## 8. Dependencies and sequencing

1. Land #513 (dispatcher routing) or close it as superseded by AGENT-01, after checking which.
2. Build the wizard UI on the existing routes (PRD-CTRL-01, 02).
3. Feedback fields (PRD-CTRL-04).
4. Acceptance records for FLX10, DDJ-400, FLX4 and Mixtour, one hardware session each.
5. The Electron cutover (`docs/prd/desktop-shell-and-distribution.md`) retires the Tauri bridge.

## 9. Open decisions

1. **Which transport is canonical for the shipped app?** Recommendation: the Rust engine reader,
   as ADR-NEW-electron-desktop-shell item 7 says, with renderer Web MIDI kept for development and
   the Tauri bridge deleted at cutover.
2. **Ship Mixxx-imported community maps (tier 2)?** The onboarding spec records GPL v2 as
   accepted. Recommendation: import them as `mixxx` provenance, marked unverified until a
   hardware record exists, and check the licensing against the go-public plan first.
3. **DDJ-400 PRs #509 and #513: finish or close?** Recommendation: rebase #509, close #513 if the
   AGENT-01 bus already routes those commands, and run the one hardware session.

## 10. Sources

- Code: `apps/webui/frontend/src/lib/rb/midi/maps/index.ts`, `midi/webmidi.svelte.ts`,
  `midi/installed-maps.ts`, `midi/midi-types.ts`, `midi/takeover-policy.ts`,
  `apps/webui/server/routes/midi_maps.py`, `apps/desktop/src-tauri/src/midi.rs`,
  `apps/audio-engine/Cargo.toml` (feature `midi`),
  `apps/webui/frontend/src/lib/components/rb/MidiPanel.svelte`, `tools/controller-probe/`.
- Docs: an internal file, `the private lane plan for controller-onboarding.md (not in the public mirror)`,
  `the private lane plan for mixtour-pro-hardening.md (not in the public mirror)`, `PARITY-TODO.md`, an internal file,
  an internal decision record,
  an internal decision record,
  an internal decision record, `.planning/REQUIREMENTS.md`.
- PRs via `gh pr view`: #508 merged Mon 31 Aug 2026; #509 and #513 open; #512 closed; #3854
  closed draft.
- Mixxx manual, Controlling Mixxx: https://manual.mixxx.org/2.5/en/chapters/controlling_mixxx
- djay Pro for Mac: https://www.algoriddim.com/djay-pro-mac
- VirtualDJ features: https://virtualdj.com/products/virtualdj/features.html
