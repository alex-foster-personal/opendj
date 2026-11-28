# webview-mcp -- drive and see inside the REAL Tauri WKWebView, cheaply

For recorder lifecycle actions in the shipped app, use `opendj mcp`:
`recorder_status`, `recorder_start`, `recorder_stop`, and `recorder_recover`
call REC's daemon routes. Arguments and recovery preconditions are documented
in `apps/opendj_cli/README.md`. The tools in this directory are for debug shells.

The iteration-speed fix for the desktop shell: an MCP server any agent
(Claude Code, Codex, Cursor) can plug in to observe and drive the running
DEBUG shell without screenshots-by-hand, without rebuilding a dmg, and at
token costs chosen per call.

## How it works

The debug binary already embeds a W3C WebDriver HTTP server
(`tauri-plugin-wdio-webdriver`, `cfg(debug_assertions)` -- the dmg has zero
webdriver surface). This MCP is a thin token-shaping layer over that seam plus
the engine's own HTTP API. No new Rust, no new release surface.

## Tools (cheapest first -- escalate, don't default upward)

| Tool         | What                                                      | Rough cost |
|--------------|-----------------------------------------------------------|------------|
| `app_state`  | engine JSON (GET /api/v1/*)                               | 0.2-0.6k tok |
| `ui_tree`    | a11y-style DOM tree with @refs, version-stamped           | 0.5-4.5k tok |
| `screenshot` | native WKWebView snapshot, retina-descaled, croppable     | ~1.6k tok  |
| `act`        | click/type/chord by @ref; auto-returns the tree DIFF      | diff-sized |
| `navigate`   | point the shell at a route                                | tiny       |
| `eval_js`    | escape hatch, raw JS in the page                          | varies     |
| `status`     | both seams healthy + current page                         | tiny       |

Honest-delivery rule: `act` dispatches synthetic DOM events and says so in
every result. The embedded driver's native input path drops hover, dblclick,
and some chords (measured in tier 2) -- synthetic reaches the same window-level
capture listeners the app installs (see `hotkeys.ts`), so nothing is silently
substituted.

Staleness rule: refs die when the tree changes. `act` on an old `tree_version`
returns an explicit "re-observe" error instead of clicking the wrong thing.

## Run it

1. Start a debug shell with the webdriver enabled and an engine to point at:

```bash
cd apps/desktop/src-tauri && cargo build
OPENDJ_ENGINE_ORIGIN=http://127.0.0.1:<engine-port> TAURI_WEBDRIVER_PORT=4456 \
  ./target/debug/opendj-desktop
```

2. Register the MCP with your agent (Claude Code shown):

```bash
claude mcp add opendj-webview \
  -e MDT_WEBVIEW_MCP_WEBDRIVER=http://127.0.0.1:4456 \
  -e MDT_WEBVIEW_MCP_ENGINE=http://127.0.0.1:<engine-port> \
  -- pnpm --dir apps/desktop exec tsx mcp/webview-mcp.ts
```

Ports are explicit everywhere -- no hidden defaults. Check the reserved-port
list before picking one (`wdio.conf.ts` documents it; smoke uses 8698/4456).

### Electron: the CDP seam

The Electron shell has no WebDriver; unpackaged builds open a Chrome DevTools
Protocol port instead (`OPENDJ_REMOTE_DEBUGGING_PORT`, packaged builds have
none). Set `MDT_WEBVIEW_MCP_CDP` in place of `MDT_WEBVIEW_MCP_WEBDRIVER` and
every tool above works the same (`cdp-driver.ts`). Setting both is an error.
`just electron-dev` starts the shell with the port open and prints the exact
`claude mcp add` line for your worktree:

```bash
claude mcp add opendj-electron \
  -e MDT_WEBVIEW_MCP_CDP=http://127.0.0.1:<frontend-port + 20000> \
  -e MDT_WEBVIEW_MCP_APP=http://127.0.0.1:<frontend-port> \
  -e MDT_WEBVIEW_MCP_ENGINE=http://127.0.0.1:<backend-port> \
  -- pnpm --dir apps/desktop exec tsx mcp/webview-mcp.ts
```

`status` reads the live page URL on every call and reports `ready: false` while
the window is on its opendj:// bootstrap page, or on any origin other than
`MDT_WEBVIEW_MCP_APP` (the `MDT_WEBVIEW_MCP_ENGINE` origin when that is unset), so poll it
after a relaunch. The same port also takes
`chrome-devtools-mcp --browser-url` if you want its performance tooling.

## Verify

`pnpm --dir apps/desktop exec tsx --test mcp/tree-diff.test.ts mcp/cdp-driver.test.ts` unit-tests how `act` diffs trees and how the CDP seam reconnects.

`pnpm --dir apps/desktop exec tsx --test mcp/cdp-driver.real.test.ts mcp/cdp-driver-timeouts.real.test.ts` runs the CDP driver against a real headless Chromium endpoint (discovery, evaluate, navigate, screenshot); it needs a Chromium-family browser binary (`CDP_TEST_BROWSER`, not a raw Electron binary, or Playwright's chromium) and fails when none is found.

```bash
just webview-mcp-smoke
```

Boots a fixture engine + debug shell + the MCP over real stdio and asserts the
whole loop, including stale-ref rejection and retina descaling. No mocks.
`pnpm --dir apps/desktop exec tsx mcp/smoke.ts --shell electron` runs the same
assertions against the Electron shell over CDP (on headless Linux, wrap it in
`xvfb-run -a -s "-screen 0 1920x1200x24"`).

## Session traces (Devin-style visual replay)

Every MCP session records itself: one PNG frame per action plus an events log,
rendered by a self-contained `trace.html` player that animates a fading red
cursor trail curving to each click (the cursor is generated -- input is
synthetic events -- so the player draws the honest equivalent). Typing and
chords appear as captions. Use it to check what today's agents actually did
and what they obviously missed.

- Location: `~/.cache/opendj-webview-mcp/traces/<session>/trace.html`
  (override with `MDT_WEBVIEW_MCP_TRACE_DIR`, disable with `=off`).
- Index: `traces/index.jsonl` -- one line per session, machine-readable.
- Expiry: sessions older than 48h are deleted on server boot (creation time
  from each session's `meta.json`; unrecognized dirs are never touched).
- Open it: serve the session dir over HTTP (`python3 -m http.server <port>`)
  or open `trace.html` directly in a browser from disk.

## When NOT to use this

- Iterating on UI/logic: use tier 0 (vite dev in a browser) -- it is faster.
- Gesture-level coverage (hover, dblclick): tier 1 Playwright webkit owns it.
- Anything against a release build: use the shipped stdio MCP instead (see
  `apps/opendj_cli/README.md` and `opendj mcp`). WebDriver stays debug-only
  (AGENT-07); installed agents get lock-file HTTP plus `ui_url` for browser MCP.
