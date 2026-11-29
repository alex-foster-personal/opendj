# Agent-native automation (PRD)

Status: Different by design as of Tue 27 Oct 2026, and the product's load-bearing differentiator.
Area map: an internal file. Code: apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts,
apps/webui/frontend/src/lib/rb/agent-orders.ts, apps/webui/server/routes/commands.py,
routes/state.py, apps/opendj_cli, apps/desktop/mcp.
Requirements: AGENT-01 to AGENT-06, AGENT-08 to AGENT-12, AGENT-14, AGENT-18 to AGENT-20,
LIVE-01, LIVE-02; open: AGENT-13, AGENT-22, AGENT-23; closed: AGENT-21 (claimed wait bounded
with 503 page_gone; leased GET /commands/next fenced on the live fresh holder); proposed: PRD-AGENT-01 to PRD-AGENT-08,
not yet allocated.

## 1. Problem and user

The users are agents: a test persona driving the installed app, an AutoDJ planner, a coding agent
checking its own change, a DJ's assistant asked to "load the next track and bring it in over 16
bars". They need to read the rig like a screen and act on it with the same commands a human's
clicks produce. If a control works only from the mouse, an agent cannot test it, use it or
notice that it broke.

## 2. What the field ships

From the capability index (vendor documents, first pass): rekordbox, Serato and Engine DJ document
no supported typed agent API. VirtualDJ has VDJScript, powerful but app-specific. Mixxx has
controller scripting and configuration. djay and DJUCED have MIDI maps and app-local assistants.
None shares one command and read model between its UI and outside programs. Parity here would
cost a vendor a rewrite of its UI wiring, which is why Open DJ treats it as the moat
(`docs/architecture.md`, "Agent-drivable").

## 3. What Open DJ has today

- **One command bus.** Every performance interaction (UI, MIDI, keyboard, agent) dispatches
  through `dispatchPerformanceCommand` in `performance-ipc.svelte.ts`, which validates exact keys
  per command type and keeps a queryable history with per-deck command ids (AGENT-01). UI code
  calls `runPerformanceCommandFromUi`; `Mixer.svelte` routes its commands through it, and the
  TopBar master mute does too (`TopBar.svelte:943`).
- **One read model.** `GET /api/v1/state/ui-mirror` returns a document a human can read like the
  screen: per deck position as ms and bars.beats, phrase, playing and audible, stems, sync,
  master, AutoPlay state, and a `controls` map with one addressable entry per operable control
  (AGENT-02, AGENT-14, AGENT-20). It returns 409 when no page is open, never an empty mirror.
- **Orders.** `POST /api/v1/commands` takes single, sequence, parallel and ramp orders with beat,
  bar and phrase durations (AGENT-03, AGENT-04). Exactly one `/performance` tab leads the order
  bus, and a backgrounded app can still be driven (AGENT-18, AGENT-19). Unclaimed orders answer
  503 no_leader; a claimed order whose page never answers within the result deadline answers 503
  page_gone; leased claim polls name the live mirror holder (AGENT-21).
- **CLI.** `opendj` (`apps/opendj_cli`) parses `[deck <n>] <verb> [args]` into one AGENT-03
  command from an 87-verb catalog (`catalog.py`, `verbs.py`), plus `status`, `api METHOD PATH`,
  `open`, `update` and track commands (AGENT-05, AGENT-12).
- **MCP.** `opendj mcp` is a stdio server shipped in the DMG payload (AGENT-11, ADR-0057). It
  registers 15 tools: `status`, `app_state`, `command`, `library`, `open_route`, `ui_url`, two
  update tools and seven genre tools (`mcp_server.py`, `mcp_update_tools.py`,
  `mcp_genre_tools.py`). Safety rails: master mute before an audible play, write-back blocked,
  destructive library verbs gated (`mcp_safety.py`).
- **OpenAPI.** `apps/webui/openapi.json` (411 operations) is dumped deterministically and checked
  for drift in CI and `just pre-push`; `apps/webui/frontend/src/lib/api-types.ts` is generated from
  it.
- **Pixel and AX path.** Every interactive control has a deck-scoped accessible name and role
  (AGENT-06, `agent-accessibility-contract.test.mjs`). `apps/desktop/mcp/webview-mcp.ts` drives
  the real debug WKWebView through embedded WebDriver; the Electron shell has a CDP seam on an
  open branch (#6830).
- **Live tier.** `tests/live/` discovers a running engine and exercises it (LIVE-01); the
  `live-debug` skill is the read-only ladder (LIVE-02).

## 4. The gap and why it matters

What breaks when a control bypasses the bus: an agent cannot press it, the mirror cannot report
it, MIDI cannot map it, the persona tests cannot cover it, and a regression in it is silent. The
architecture doc calls such a control a defect even when it works.

Known gaps:

1. **TopBar residue.** Drawer and overlay open state and controls that write straight to the
   engine without a mirror entry are still off the bus (`PARITY-TODO.md`, TopBar item, issue
   #2853).
2. **Context menus.** Track offline and cloud-only, crate sync, eject and status, and several
   playlist actions have no agent endpoint (`PARITY-TODO.md`, Context-menu parity backlog).
3. **Prefix rule hides whole features.** The CLI `api` verb and MCP `app_state` accept only
   `/api/v1/*` (`mcp_safety.py:125`). The sets router also mounts at `/api/v1/sets` (issue #11818);
   `/api/sets` remains a one-release alias until agents default to the v1 prefix.
4. **No static bypass check.** This review found no lint or test that fails when a component writes to
   the engine directly. AGENT-14 counts addressable controls; it does not prove each one is
   dispatched.
5. **The read path for a few UI readouts is write-only** (the top-bar performance card,
   `PARITY-TODO.md` line 45).
6. **Updater on CLI and MCP is open** (AGENT-13).

## 5. Requirements

1. PRD-AGENT-01 (agent parity, the rule itself): every operable control on every route has a
   typed command or route an agent can call, and every visible state an agent can read; the
   parity audit lists any control without both, and the list is empty before a UI PR merges.
2. PRD-AGENT-02 (fail fast): a command with unknown keys, out-of-range values or an inert target
   is refused with a named error; an inert control is listed as `inert` in the mirror, never
   reported as working.
3. PRD-AGENT-03: a static check fails the build when a Svelte component calls the audio engine or
   writes engine state without going through the dispatcher.
4. PRD-AGENT-04: one prefix rule for agent surfaces; every product route is under `/api/v1`, or
   the CLI and MCP allow-list names each exception.
5. PRD-AGENT-05: the MCP server exposes typed tools for the high-use flows (load, play, mix,
   record, stems, lyrics, playlists) rather than only the generic `command` and `app_state`
   proxies, each documented with its order shape.
6. PRD-AGENT-06: every order returns per-step status and the mirror delta; a step that cannot be
   measured returns `unknown` with a reason.
7. PRD-AGENT-07: a parity report (`just parity-report` or equivalent) prints, per route, operable
   controls, dispatched controls and mirrored state, as counts against each other.
8. PRD-AGENT-08: the agent surface on an installed app needs no repo checkout for any feature the
   UI offers (closes AGENT-13 and the recorder gap).

## 6. Non-goals

- Exposing audio or full beatgrids over MCP; tools return small JSON.
- Letting agents bypass safety rails (master mute, write-back block) for convenience.
- A remote multi-user control service; the surface is loopback.

## 7. Quality signal

- **Proxy (hygiene, an invariant rather than a value):** dispatched controls over operable
  controls per route, from the parity report, must equal 1.0. Mirrored state fields over visible
  state fields, same rule. Both counted against each other, never against a recorded number
  (the AGENT-14 pattern).
- **Second proxy:** persona runs (AGT-02) that complete their scripted flows through the agent
  surface alone, without the pixel path.
- **Veto conditions:** any UI PR that adds a control absent from the mirror or the bus; any
  command whose UI and agent results diverge; any MCP tool that reports success on a measurement
  it did not make.

## 8. Dependencies and sequencing

1. The static bypass check (PRD-AGENT-03) first; it stops the debt growing.
2. Close the TopBar and context-menu residue.
3. Fix the prefix rule (PRD-AGENT-04) with the recorder move.
4. Typed MCP tools, starting with the AutoDJ set from #5822.

## 9. Open decisions

1. **Generic proxy tools or typed tools on MCP?** Recommendation: keep `command` and `app_state`
   as escape hatches, and add typed tools per flow, because agents choose better from a small
   named catalog than from 411 operations.
2. **Where the parity audit runs.** Recommendation: as a CI check on every PR that touches
   `apps/webui/frontend/src/lib/components`, failing on any new uncovered control.
3. **Should `/api/sets` move under `/api/v1`?** **Closed (issue #11818):** mounted at
   `/api/v1/sets` with `/api/sets` as a one-release alias.

## 10. Sources

- Code: `apps/webui/frontend/src/lib/rb/performance-ipc.svelte.ts`, `agent-orders.ts`,
  `agent-duration.ts`, `apps/webui/frontend/src/lib/components/rb/TopBar.svelte`,
  `apps/opendj_cli/catalog.py`, `verbs.py`, `mcp_server.py`, `mcp_safety.py`,
  `mcp_update_tools.py`, `mcp_genre_tools.py`, `apps/desktop/mcp/webview-mcp.ts`,
  `apps/webui/openapi.json`, `justfile` (openapi dump and pre-push drift step).
- Tests: `apps/webui/frontend/tests/unit/ui-mirror-controls.test.mjs`,
  `agent-accessibility-contract.test.mjs`, `midi-dispatch.test.mjs`.
- Docs: `docs/architecture.md` ("Agent-native parity, the load-bearing constraint"),
  `PARITY-TODO.md`, `apps/opendj_cli/README.md`, `apps/desktop/mcp/README.md`,
  an internal decision record,
  an internal file, `.planning/REQUIREMENTS.md`.
- PRs via `gh pr view`: #5822 and #6830 open.
- VirtualDJ settings catalog: https://virtualdj.com/manuals/virtualdj/appendix/optionslist.html
- Mixxx manual: https://manual.mixxx.org/
