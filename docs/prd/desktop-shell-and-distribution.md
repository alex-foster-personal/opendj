# Desktop shell and distribution (PRD)

Status: Partial as of Tue 27 Oct 2026, with four named gaps: (1) the Electron cutover, (2) native
crash reporting, (3) Windows, (4) mobile. Area map: (private path). Code:
apps/desktop/src-tauri, apps/desktop/electron, apps/audio-engine, scripts/build_engine_payload.py,
scripts/ship_dmg.sh, scripts/release.sh.
Requirements: INSTALL-01 to INSTALL-38 (shipped set), ELECTRON-01 to ELECTRON-07,
ELECTRON-20 to ELECTRON-22, OPS-14, OPS-15, OPS-27, OBS-02 to OBS-07, ERRCAP-01, NAE-08, NAE-14;
open: ELECTRON-08, ELECTRON-09, OBS-01, AGENT-13, NATIVE-13; v2: CROSS-01, CROSS-02; proposed:
PRD-DESK-01 to PRD-DESK-09, not yet allocated.

Correction to the inventory row and the gap list of Mon 31 Aug 2026: signing, auto-update and
telemetry are no longer missing. A Developer ID signed and notarized DMG shipped (OPS-14, Wed 2
Sep 2026), the in-app updater completed a real N to N+1 round trip (OPS-15, Tue 15 Sep 2026), and
the DMG ships Sentry behind test-user consent (OBS-04, OBS-05). The four gaps above are what
remains.

## 1. Problem and user

A stranger who hears about Open DJ must be able to download it, open it without a security
warning, play a track, get updates without reinstalling, and have a crash reach the team without
sending their library. Today that works on Apple silicon Macs through the Tauri shell. It does not
work on Windows or a phone, and the shell itself is mid-migration.

## 2. What the field ships

The live DJ products in the capability index ship desktop installers for macOS and Windows, and
Mixxx also ships Linux (vendor pages linked from the index). djay Pro also ships on mobile
(Algoriddim product pages; the exact platform list is unconfirmed for this PRD). Self-update is
normal across the field; crash reporting is not publicly documented by most vendors. Per-vendor
platform claims were not re-verified for this PRD and should be before any comparison is
published.

## 3. What Open DJ has today

- **Tauri shell, shipping.** `apps/desktop/src-tauri/src/main.rs` starts the bundled engine on an
  OS-assigned loopback port, waits for health, and loads a bootstrap page that shows a setup
  screen naming the failure and fix when the engine is unreachable (INSTALL-01, INSTALL-02,
  INSTALL-14). `supervisor.rs` reaps a dead engine and restarts on a fresh port (INSTALL-23).
  A second launch focuses the existing window (INSTALL-24); quit always ends the shell
  (INSTALL-33, INSTALL-36). v1 ships on the signed Tauri DMG (ELECTRON-08 note, Thu 1 Oct 2026).
- **Electron shell, built beside it.** `apps/desktop/electron/src` is a 1:1 TypeScript port
  (`supervisor.ts`, `engine.ts`, `launch.ts`, `policy.ts`, `preload.ts`), with context isolation,
  a sandboxed preload, one origin-checked bridge, loopback-only navigation and permissions, and
  `electron-updater` (`updater.ts`) (ELECTRON-01 to ELECTRON-07, ELECTRON-20 to ELECTRON-22;
  `(private path)`, proposed). Cutover is plan 21-02.
- **Rust audio engine.** `odj-audio` (`apps/audio-engine/`) is its own process, supervised by the
  Python engine, never the shell; the shell only passes `ODJ_AUDIO_BIN` (NAE-08, NAE-14,
  `(private path)`, proposed). Rust engine mode is opt-in in
  Settings (NAE-13); Web Audio stays the default until null tests and a hardware pass agree.
- **Build and sign.** `scripts/build_engine_payload.py` stages a relocatable payload and refuses a
  stale SPA (INSTALL-08); `just dmg` verifies what it built (INSTALL-03); `scripts/ship_dmg.sh`
  signs, notarizes and staples; secrets come from Doppler, never the repo (INSTALL-04, OPS-14).
  Known gap from OPS-14: only the DMG is stapled; the installed app relies on Apple's online
  ticket lookup (#822).
- **Update channel.** The engine answers `GET /api/v1/update/check`; only the shell applies, and
  only after verifying the package signature itself (`docs/auto-update.md`). The feed is a public
  `latest.json`; `scripts/release.sh` refuses unsigned or non-monotonic releases.
- **Telemetry.** Sentry ships in the payload (OBS-04), holds every send until the tester consents
  (OBS-05), never sends while a deck is playing (OBS-02), traces only on opt-in (OBS-03), and
  offers session replay with track titles masked (OBS-06).
- **Windows.** The engine imports and starts on Windows (INSTALL-38). Product work sits on the
  `windows-parity` branch and about ten open PRs (#6800, #6891, #6912, #7102 and others); CROSS-02
  is v2 and NATIVE-13 (the Windows parity gate) is open.
- **Arm64 only** for v1 (INSTALL-05).

## 4. The gap and why it matters

1. **Electron cutover.** WKWebView has no Web MIDI and no `setSinkId`, so controllers and a cue
   output need native bridges in the shipped app. The cutover is blocked on kill criteria none of
   which is measured on a Mac yet (press-to-audible p99 within 30 ms, deck load no slower, idle
   memory no more than about 250 MB above Tauri) and on a CoreAudio output probe with no Electron
   port (ADR, Consequences).
2. **Native crash reporting.** Sentry covers the Python engine and the page. I did not find Sentry
   or a crash reporter in `apps/desktop/src-tauri/src`, `apps/desktop/electron/src` or
   `apps/audio-engine`; a Rust engine panic or a shell crash is visible only in local logs. OBS-01
   (stable error ids across engine and client) is open.
3. **Windows.** No Windows build reaches a user; the parity gate has never run green on main.
4. **Mobile.** Nothing in the repository; the gap list records that the maintainer wants UI design sketches
   first.

## 5. Requirements

1. PRD-DESK-01: the shipped DMG uses the Electron shell once the three kill criteria are measured
   on a Mac and pass; until then Tauri ships and the criteria are reported as `unknown`, not as a
   pass.
2. PRD-DESK-02 (agent parity): every shell action a user can take (check, apply update, navigate,
   quit, choose folder, choose output) has an HTTP route or `opendj` verb on the installed app
   (extends AGENT-12; closes AGENT-13).
3. PRD-DESK-03 (fail fast): an engine, audio engine or shell failure shows a named state with the
   fix; the app never renders a UI over a dead engine, and a build with a missing signing input
   fails rather than ships unsigned.
4. PRD-DESK-04: shell crashes and `odj-audio` panics are captured with the build sha, held behind
   the same consent and live-deck gates as engine errors, and carry an OBS-01 stable id.
5. PRD-DESK-05: the installed `.app` is stapled, not only the DMG (#822).
6. PRD-DESK-06: an update installs only a package whose signature the shell verified, on both
   shells, and a failed apply leaves the running version intact.
7. PRD-DESK-07: a Windows x64 installer that passes the same installed-app acceptance as the Mac
   (import, deck load, audible playback, stems, lyrics, clean quit).
8. PRD-DESK-08: a universal or Intel build decision is recorded, with the measured cost.
9. PRD-DESK-09: a mobile scope document (companion remote, library browser, or full player) exists
   before any mobile code.

## 6. Non-goals

- The Mac App Store (sandboxing conflicts with the bundled engine; revisit separately).
- Linux packaging in this PRD (CROSS-01, v2).
- A browser-only hosted version.

## 7. Quality signal

- **Proxies (hygiene, mimicked from standard release practice):** clean-machine install to first
  audible track, measured by the installed-app acceptance (`(private path)`);
  update round-trip success rate from N to N+1; `spctl` accepted on the installed app with no
  network; crash-free session share from Sentry for consented testers.
- **Cutover gate:** press-to-audible p99 at or under 30 ms (LATENCY-01), deck load no slower than
  Tauri, idle memory within about 250 MB of Tauri.
- **Veto conditions:** any release not notarized; any update applied without the shell's own
  signature check; any telemetry event sent while a deck is live or before consent; any build
  identity chip that disagrees with `/api/v1/build-info`.

## 8. Dependencies and sequencing

1. Measure the three cutover criteria on a Mac; port the output probe (plan 21-02).
2. Native crash capture in both shells and `odj-audio` (PRD-DESK-04).
3. Staple the app (PRD-DESK-05).
4. Windows, on Electron and the Rust engine, per #7102's master plan.
5. Mobile scope after design sketches.

## 9. Open decisions

1. **Cut over to Electron in v1.1 regardless of memory?** Recommendation: cut over only if latency
   and load pass; accept the memory cost if it is within the stated bound, since it removes three
   native bridges.
2. **Windows on Tauri or only on Electron?** Recommendation: Electron only; building Windows on the
   shell being retired doubles the work.
3. **Crash reports from native code by default?** Recommendation: same consent gate as engine
   errors, no separate opt-in.

## 10. Sources

- Code: `apps/desktop/src-tauri/src/main.rs`, `launch.rs`, `supervisor.rs`, `midi.rs`,
  `output_health.rs`, `apps/desktop/src-tauri/tauri.conf.json`,
  `apps/desktop/electron/src/updater.ts`, `supervisor.ts`, `policy.ts`, `apps/audio-engine/`,
  `scripts/build_engine_payload.py`, `scripts/ship_dmg.sh`, `scripts/release.sh`,
  `apps/engine_core/update_channel.py`.
- Docs: `(private path)`, `apps/desktop/README.md`, `docs/auto-update.md`,
  `(private path)`,
  `(private path)`, `(private path)`,
  `(private path)`, `.planning/REQUIREMENTS.md`.
- PRs via `gh pr list`: Windows PRs #6800, #6891, #6912, #7102 open; #3867 closed draft (Electron
  21-01 build); #6876 open (Electron primary-shell ADR).
- djay Pro for Mac: https://www.algoriddim.com/djay-pro-mac
- Mixxx manual: https://manual.mixxx.org/
- Engine DJ Desktop: https://enginedj.com/software/enginedj-desktop
