/**
 * The ways back into setup, driven through a real browser.
 *
 * The unit suite (tests/unit/setup-entry-points.test.mjs) executes the shared
 * decision module for real and pins the markup by source shape. What it
 * CANNOT do is press Cmd+, and watch a dialog appear, which is the whole
 * claim of feature 1: a keyboard accelerator that the sidebar button only
 * advertises. So that is what this suite does, end to end, with no stubs.
 *
 * WHY THIS FILE HAS NO CONFIG OF ITS OWN. It is a tier-1 suite: same dev
 * server, same daemon, same viewport as smoke.spec.ts and library.spec.ts, so
 * it is picked up by the root playwright.config.ts along with them. It is ALSO
 * named by playwright.webkit-deckload.config.ts, which runs it under webkit
 * against the engine-served production build, because that is the only place
 * the accelerator meets the production transform and the only place the build
 * identity chip states an address that was ever in doubt.
 *
 * WHY EVERY NAVIGATION GOES THROUGH gotoShellReady. This is an SPA
 * (`ssr = false`, static fallback index.html), so `page.goto` resolves on the
 * load event of a document whose body is still EMPTY, and the Cmd+, listener
 * is installed by the ROOT LAYOUT's onMount. A chord pressed in that gap is
 * delivered to a window with no listener and is silently lost. Under vite the
 * gap is small enough to get away with; under webkit against the production
 * bundle it is not, and two of these tests failed exactly that way while a
 * third doing the same thing on the same route passed.
 *
 * The gate is NOT a sleep and NOT a retried keypress. toggleSettings() is a
 * TOGGLE, so a second chord would close the dialog the first one opened, and
 * a retry loop would convert a real regression into a coin flip. It waits for
 * `window.__mdtPerfLog`, which the root layout installs via
 * startAppInstruments() on the line AFTER installSettingsHotkeys() in the same
 * onMount. That ordering is the whole point: if the global is there, the
 * listener is there. A broken accelerator still fails, because the gate only
 * removes the race, never the assertion.
 *
 * WHAT THE WIZARD IS NOW. It is an OVERLAY over the live performance view,
 * not a page. /setup is still a door -- bookmarks, SETUP_ROUTE and agent
 * flows all point at it -- but it opens the dialog and hands the browser on
 * to the host route. So every entry point below is checked for the DIALOG,
 * and the URL it settles on is the app, not a wizard screen.
 *
 * THE FAILURE STATES ARE CHECKED WITHOUT A SINGLE STUB. Under the webkit
 * artifact config the engine runs with HOME pointed at a sandbox directory,
 * so `~/Library/Pioneer/rekordbox/master.db` genuinely is not there and
 * detection genuinely reports `rekordbox_not_found`. Under the chromium/vite
 * config it is the lane engine on a machine that has rekordbox, so detection
 * genuinely succeeds. The suite therefore ASKS the API which world it is in
 * and asserts the matching contract -- real data both times, and the harder
 * half runs exactly where a tester meets it.
 *
 * Requirements:
 *
 * - ✔︎ Cmd+, opens the settings surface from the app shell AND from
 *   /performance, because the accelerator is installed at the root layout.
 * - ✔︎ "Run setup" from that surface opens the setup dialog over the app.
 * - ✔︎ The /admin Setup action opens the same dialog.
 * - ✔︎ /setup deep-links to the same dialog rather than 404ing or rendering a
 *   second wizard.
 * - ✔︎ The detect step ALWAYS offers three enabled ways forward, whatever
 *   detection found.
 * - ✔︎ A fatal blocker renders as an alert in the danger colour, with the
 *   reason Continue is refused visible INLINE.
 * - ✔︎ No console errors on the way, so a working navigation cannot hide a
 *   broken request.
 *
 * Acceptance tests:
 *
 * - [if] Cmd+, does nothing on /performance [then ⛔️] the accelerator is
 *   label-only outside the app shell.
 * - [if] "Run setup" is present but inert [then ⛔️] the entry point is
 *   decoration.
 * - [if] the Setup action opens no dialog [then ⛔️] the operator panel's route
 *   into setup is wrong.
 * - [if] the overlay renders its "daemon not identified yet" refusal after
 *   any entry point [then ⛔️] the capability probe is being raced again.
 * - [if] a chord is pressed before the root layout's onMount has run [then ⛔️]
 *   the suite reports a lost keystroke as a missing accelerator.
 * - [if] any of the three escape buttons is disabled on the detect step
 *   [then ⛔️] a first-run user can be dead-ended, which is the whole bug.
 * - [if] a fatal blocker's sentence is not red [then ⛔️] the failure reads as
 *   ordinary prose, which is exactly what a tester reported.
 */
import type { APIRequestContext, APIResponse, Page } from '@playwright/test';
// Browser configs get @playwright/test itself; the Electron shell config gets the shell (ELECTRON-6208).
import { test, expect } from './support/shell-test';

import { spendBootLanding } from './support/boot-landing';
import { appendEmptyRescueSnapshot } from './support/rescue-snapshot';

/** The chord, spelled once. Playwright maps Meta to Command on macOS and to
 * the Windows key elsewhere; the handler accepts either meta or ctrl, so the
 * platform-correct modifier is what gets pressed. */
const SETTINGS_CHORD = process.platform === 'darwin' ? 'Meta+Comma' : 'Control+Comma';
// A same-origin tab opens in well under a second on every gate host; 15 s is
// generous headroom for a loaded runner while leaving most of the test budget.
const NEW_TAB_TIMEOUT_MS = 15_000;
// One live manifest GET on github.com; four attempts plus 2/4/6 s backoffs must stay under the root 30 s test budget.
const MANIFEST_REQUEST_TIMEOUT_MS = 3_000;

/** Real GET to the external release manifest with a per-request timeout. Transport failures skip as UNMEASURED. */
type TauriFeed = {
	version?: string;
	platforms?: Record<string, { url?: string; signature?: string }>;
};
type FeedEntry = { version: string; url: string; signature: string };

/** The darwin-aarch64 build a Tauri `latest.json` feed offers. */
function _tauriFeedEntry(feed: TauriFeed): FeedEntry {
	const entry = feed.platforms?.['darwin-aarch64'];
	return { version: feed.version ?? '', url: entry?.url ?? '', signature: entry?.signature ?? '' };
}

/** The arm64 zip an electron-updater `latest-mac.yml` feed offers, with its sha512. */
function _electronFeedEntry(yml: string): FeedEntry {
	const version = /^version:\s*(\S+)\s*$/m.exec(yml)?.[1] ?? '';
	const entry = /^- url:\s*(\S+-arm64-mac\.zip)\s*\n\s+sha512:\s*(\S+)\s*$/m.exec(yml);
	return { version, url: entry?.[1] ?? '', signature: entry?.[2] ?? '' };
}

async function getReleaseManifest(
	request: APIRequestContext,
	endpoint: string
): Promise<APIResponse> {
	try {
		return await request.get(endpoint, { timeout: MANIFEST_REQUEST_TIMEOUT_MS });
	} catch (cause: unknown) {
		const message =
			cause instanceof Error ? cause.message.replace(/\s+/g, ' ').trim() : String(cause);
		test.skip(true, `UNMEASURED: release manifest ${endpoint} transport error: ${message}`);
		throw new Error('unreachable after UNMEASURED skip');
	}
}

const settingsDialog = (page: Page) => page.getByRole('dialog', { name: 'Settings' });
const setupDialog = (page: Page) => page.getByRole('dialog', { name: 'First-run setup' });
const runSetupButton = (page: Page) => page.getByRole('button', { name: 'Run setup', exact: true });

/** The route the overlay is drawn over. Spelled once here, and it must match
 * SETUP_HOST_ROUTE in $lib/setup/run-setup. The performance route writes its
 * own deep-link query (`?playlist=all`, performance-deeplink.ts since commit d1d6dcaee)
 * via replaceState once it boots, so the path is pinned and the query is not. */
const HOST_ROUTE = /\/performance\/?(?:\?[^#]*)?$/;

/** The three ways forward the detect step must ALWAYS offer. */
const ESCAPE_LABELS = ['Look again', 'Choose a folder instead', 'Continue without importing'];

/** The sentence that means the capability probe was read before it answered.
 * It must never be on screen after a deliberate navigation into setup. */
const PROBE_RACE = /daemon not identified yet/;

/**
 * Navigate, then wait until the root layout's onMount has actually run.
 *
 * `__mdtPerfLog` is installed by startAppInstruments(), which the root layout
 * calls on the line after installSettingsHotkeys(). Waiting for it therefore
 * proves the keydown listener is on window, which `page.goto` alone does not:
 * in SPA mode goto resolves against an empty body.
 */
async function gotoShellReady(page: Page, path: string): Promise<void> {
	await page.goto(path);
	await page.waitForFunction(
		() => typeof (window as unknown as { __mdtPerfLog?: unknown }).__mdtPerfLog === 'function',
		undefined,
		{ timeout: 30_000 }
	);
}

/** The root Playwright suite shares one engine; unload decks a prior spec may have left loaded. */
async function unloadSharedEngineDecks(page: Page): Promise<void> {
	await gotoShellReady(page, '/performance?muted=1');
	await page.waitForFunction(
		() =>
			(window as { musicDjToolsPerformance?: { version: number } }).musicDjToolsPerformance
				?.version === 1,
		undefined,
		{ timeout: 30_000 }
	);
	await page.evaluate(async () => {
		const perf = window.musicDjToolsPerformance;
		if (perf === undefined) return;
		for (const deck of [1, 2, 3, 4] as const) {
			if (perf.query().decks[deck].stable_id !== null) {
				await perf.dispatch({ type: 'unload', deck });
			}
		}
	});
}

/**
 * The wizard is on screen as an OVERLAY over the app.
 *
 * Not a URL assertion about /setup any more: /setup is a door that opens the
 * dialog and hands the browser on to the host route, so asserting the old URL
 * would pin the redirect's transient middle rather than the outcome.
 */
async function expectWizard(page: Page): Promise<void> {
	const dialog = setupDialog(page);
	await expect(dialog).toBeVisible();
	await expect(page).toHaveURL(HOST_ROUTE);
	await expect(dialog.getByRole('heading', { name: 'First-run setup' })).toBeVisible();
	await expect(dialog.locator('.steps .step').first()).toContainText('Welcome');
	await expect(page.getByText(PROBE_RACE)).toHaveCount(0);
	// The app is BEHIND it, not replaced by it. .perf-root is the performance
	// view's own root; an overlay that covered the app would have no reason to
	// be an overlay.
	await expect(page.locator('.perf-root').first()).toBeVisible();
}

/** What detection genuinely reports on the engine behind THIS run. No stub:
 * the webkit config sandboxes HOME so rekordbox really is absent, and the
 * vite config talks to a lane engine where it really is present. */
async function fatalBlockers(page: Page): Promise<string[]> {
	const body = await page.evaluate(async () => {
		const response = await fetch('/api/v1/setup/detect/rekordbox');
		return (await response.json()) as { blockers?: string[] };
	});
	return (body.blockers ?? []).filter((code) => code !== 'rekordbox_share_missing');
}

test.describe('setup entry points', () => {
	test('Cmd+, opens settings, and Run setup lands on the wizard', async ({ page }) => {
		// The root suite shares one engine across specs, and every /performance
		// load auto-restores the engine's newest rescue snapshot. An earlier
		// spec's loaded decks were restored into this page, which then asked
		// for their online artwork and logged the 404s the console assertion
		// below caught (#6244). Pin restore's input to empty decks.
		await appendEmptyRescueSnapshot(page.request);
		// No rb-meta allowlist here on purpose. This suite's library is entirely
		// locally imported, so every listing row reports has_rb_mapping false and
		// the browser issues no rb-meta request at all. The 404 that used to be
		// filtered out here is doubly gone: #505 made the endpoint answer 200 for
		// such a track, and the flag stops the request being made. A /rb-meta
		// console error reappearing is a real regression the gate should catch.
		const errors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() !== 'error') return;
			errors.push(`${msg.text()} [${msg.location()?.url ?? ''}]`);
		});

		// BuildIdentity issues GET /api/v1/update/check from onMount on first
		// navigation; register before goto so the initial check cannot race past
		// the test. Capture the response as soon as it arrives; wait here for
		// status and URL only: the JSON body is read later via page.request.get
		// (below), not from this Response, because Run setup navigates to the
		// wizard overlay and response.json() on the page's copy fails in the
		// Electron shell with "No resource with given identifier found" or
		// "Target page, context or browser has been closed" once navigation
		// completes, or never finishes loading afterward (main + PR #8351, Tue 3 Nov 2026).
		const updateCheckResponsePromise = page.waitForResponse((response) =>
			response.url().includes('/api/v1/update/check')
		);

		// Spend PERFMODE-11's cold-open redirect before `/`: otherwise Gig mounts
		// early, ui-mirror PUT/GET races Run setup's deliberate `/performance`
		// handoff, and Chromium logs a designed 409 on `/api/v1/state/ui-mirror`.
		// Same pattern as smoke.spec.ts and the build-identity test below.
		await spendBootLanding(page);
		await unloadSharedEngineDecks(page);
		await gotoShellReady(page, '/');
		await expect(settingsDialog(page)).toHaveCount(0);

		await page.keyboard.press(SETTINGS_CHORD);
		await expect(settingsDialog(page)).toBeVisible();

		await runSetupButton(page).click();
		await expectWizard(page);

		// BuildIdentity's update check must have been issued and answered by the
		// engine with the endpoint it is configured to read. The manifest behind
		// that endpoint lives on github.com and is validated in its own test
		// below, so an outage there cannot discard this test's local evidence.
		// The page's own response proves BuildIdentity issued the check and the
		// engine answered it. Its body is read with a fresh request, not from the
		// page: Run setup navigates to the wizard, and the page's copy of the body
		// is gone or never finishes loading after that ("No resource with given
		// identifier found", or a hang to the test timeout), which failed about
		// half of main's Electron shell runs (Tue 3 Nov 2026).
		const updateCheckResponse = await updateCheckResponsePromise;
		expect(updateCheckResponse.status()).toBe(200);
		const updateCheckBody = (await (await page.request.get(updateCheckResponse.url())).json()) as {
			endpoint: string;
		};
		expect(updateCheckBody.endpoint).toMatch(/^https:\/\//);

		// The USB panel's 503 is a DESIGNED refusal, not a fault, and it is the
		// one console error this page can legitimately emit on a CI host.
		// LibraryNav mounts on '/' and polls GET /api/v1/usb/volumes every 5s
		// (startUsbWatch, added by e474e66a2 LIBMX-13, Sun 13 Sep 2026); that
		// route answers 503 `unsupported_platform:<os>` on anything that is not
		// darwin (df1987077, Sun 31 Aug 2026 - it refuses rather than returning
		// an empty list that would read as "nothing is plugged in"). The CI
		// runner is Linux, so 503 is the CORRECT answer there and WebKit logs
		// the refused fetch itself; the app handles it (usbTracker.lastError)
		// and logs nothing of its own.
		//
		// The allowance is deliberately pinned to that one endpoint AND that
		// one status, so a usb/volumes 500, any other endpoint's failure, and
		// any app-emitted console error all still fail this assertion.
		const usbCapabilityRefusal = /status of 503 .*\/api\/v1\/usb\/volumes/;
		// Same shape: no rekordbox on this machine is a designed 404 that
		// RekordboxFoldersOffer handles by showing no row (LIBORG-16489).
		const noRekordboxHere = /status of 404 .*\/api\/v1\/rekordbox\/folders\/plan/;
		// Run setup is a designed `/` -> `/performance` handoff (openSetupOverlay,
		// then `/setup` replaceState to HOST_ROUTE). First-run (GET /api/v1/setup/status)
		// and library-refresh (health + pane `all`) fetches started on `/` are aborted
		// in flight by it. WebKit logs TypeError: Load failed (...); Chromium logs
		// Failed to fetch. Pin those two app prefixes AND that abort-class
		// TypeError only, so a first-run 500, library-refresh 404, dynamically
		// imported module failures, and any other console.error still fail here.
		const designedHandoffAbort =
			/\[library\] first-run check failed TypeError: (Load failed(?: \([^)]+\))?|Failed to fetch)/;
		const libraryRefreshAbort =
			/\[library-refresh] .+ refresh failed: TypeError: (Load failed(?: \([^)]+\))?|Failed to fetch)/;
		expect(
			errors.filter(
				(e) =>
					!e.includes('favicon') &&
					!usbCapabilityRefusal.test(e) &&
					!noRekordboxHere.test(e) &&
					!designedHandoffAbort.test(e) &&
					!libraryRefreshAbort.test(e)
			)
		).toEqual([]);
	});

	test('the release manifest the engine names is reachable and well-formed', async ({ request }) => {
		// Separate from the setup-flow test above on purpose (Codex P2 on #3732):
		// the endpoint is the release manifest on github.com, not this engine, so
		// a 5xx here is the CDN or the runner's egress failing to answer, which
		// says nothing about the build under test. Returned 5xx responses and
		// transport-level inability to measure the external host (timeout, DNS,
		// connection) are retried or bounded, then reported UNMEASURED rather than
		// a red verdict, without taking any local assertion down with it. A 200 is
		// asserted in full and a 404 (a missing manifest) still fails.
		const updateCheck = await request.get('/api/v1/update/check');
		expect(updateCheck.status()).toBe(200);
		const { endpoint } = (await updateCheck.json()) as { endpoint: string };
		let manifestResponse = await getReleaseManifest(request, endpoint);
		for (let attempt = 1; attempt < 4 && manifestResponse.status() >= 500; attempt += 1) {
			await new Promise((resolve) => setTimeout(resolve, 2_000 * attempt));
			manifestResponse = await getReleaseManifest(request, endpoint);
		}
		test.skip(
			manifestResponse.status() >= 500,
			`UNMEASURED: release manifest ${endpoint} answered ${manifestResponse.status()} after 4 attempts`
		);
		expect(manifestResponse.status()).toBe(200);
		// The engine reads electron-updater's latest-mac.yml since #8807 (Thu 5 Nov);
		// latest.json is the retired Tauri feed. Parse whichever the engine names.
		const manifest = endpoint.endsWith('.json')
			? _tauriFeedEntry((await manifestResponse.json()) as TauriFeed)
			: _electronFeedEntry(await manifestResponse.text());
		expect(manifest.version.length).toBeGreaterThan(0);
		expect(manifest.url.length).toBeGreaterThan(0);
		expect(manifest.signature.length).toBeGreaterThan(0);
	});

	test('the accelerator also works on /performance', async ({ page }) => {
		// The hotkey is installed from the ROOT layout precisely because
		// /performance bypasses the app shell and its sidebar button.
		await gotoShellReady(page, '/performance');
		await page.keyboard.press(SETTINGS_CHORD);
		await expect(settingsDialog(page)).toBeVisible();
		await expect(runSetupButton(page)).toBeEnabled();
	});

	test('Run setup from /performance keeps the host URL', async ({ page }) => {
		// SETUP-12768: visiting /setup remounts the performance route and stops a
		// live deck. Re-arming setup must raise the overlay in place.
		await gotoShellReady(page, '/performance');
		const before = new URL(page.url());
		await page.keyboard.press(SETTINGS_CHORD);
		await expect(settingsDialog(page)).toBeVisible();
		await runSetupButton(page).click();
		await expectWizard(page);
		// The library pane writes its own selection (`?playlist=all`) with
		// replaceState once its first pane loads, which can land after
		// `before` is read. That is the host keeping state, not leaving: the
		// path must not change and no query the host already had may be lost.
		const after = new URL(page.url());
		expect(after.pathname).toBe(before.pathname);
		for (const [name, value] of before.searchParams) {
			expect(after.searchParams.get(name), `host query ${name} kept`).toBe(value);
		}
		await expect(page.getByTestId('reload-resume-banner')).toHaveCount(0);
	});

	test('the Run setup action is reachable before typing anything', async ({ page }) => {
		// It lives outside the collapsible body on purpose. An entry point you
		// can only reach by first searching for it is not an entry point.
		await gotoShellReady(page, '/');
		await page.keyboard.press(SETTINGS_CHORD);
		await expect(runSetupButton(page)).toBeVisible();
	});

	test('the admin Setup action lands on the wizard', async ({ page }) => {
		await gotoShellReady(page, '/admin');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs).toBeVisible();
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'Setup' })).toHaveCount(0);
		await page.getByRole('button', { name: 'Setup' }).click();
		await expectWizard(page);
	});

	test('default admin tab shows farm KPI ledger first, not lyrics generator', async ({ page }) => {
		await gotoShellReady(page, '/admin');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'Lyrics generator' })).toHaveAttribute(
			'aria-selected',
			'false'
		);
		const firstPanelHeading = page.locator('section.panel h3').first();
		await expect(firstPanelHeading).toHaveText('Demucs farm KPI ledger');
		await expect(page.locator('#lyrics-generator')).toHaveCount(0);
	});

	test('the admin Lyrics generator tab shows lyrics panel first', async ({ page }) => {
		await gotoShellReady(page, '/admin?tab=lyrics');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'Lyrics generator' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'false'
		);
		await expect(page.locator('section.panel h3').first()).toHaveText('Lyrics generator');
		await expect(page.locator('#lyrics-generator')).toBeVisible();
	});

	test('the admin Quality ratchet tab shows the ratchet panel', async ({ page }) => {
		await gotoShellReady(page, '/admin?tab=quality');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'Quality ratchet' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'false'
		);
		await expect(page.getByRole('heading', { name: 'Code quality ratchet' })).toBeVisible();
	});

	test('the admin Diagnostics tab is visible but not selected by default', async ({ page }) => {
		await gotoShellReady(page, '/admin');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		const diagnostics = tabs.getByRole('tab', { name: 'Diagnostics' });
		await expect(diagnostics).toBeVisible();
		await expect(diagnostics).toHaveAttribute('aria-selected', 'false');
		const playground = tabs.getByRole('tab', { name: 'Playground' });
		await expect(playground).toBeVisible();
		await expect(playground).toHaveAttribute('aria-selected', 'false');
	});

	test('the admin Playground tab shows API and SQL consoles', async ({ page }) => {
		await gotoShellReady(page, '/admin?tab=playground');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'Playground' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'false'
		);
		await expect(page.getByRole('heading', { name: 'API console' })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'SQL console' })).toBeVisible();
	});

	test('the admin Diagnostics tab shows diagnostics sections', async ({ page }) => {
		await gotoShellReady(page, '/admin?tab=diagnostics');
		const tabs = page.getByRole('tablist', { name: 'admin sections' });
		await expect(tabs.getByRole('tab', { name: 'Diagnostics' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(tabs.getByRole('tab', { name: 'KPI ledger' })).toHaveAttribute(
			'aria-selected',
			'false'
		);
		await expect(page.getByRole('heading', { name: 'Capability probe' })).toBeVisible();
	});

	test('/setup deep-links into the overlay instead of 404ing', async ({ page }) => {
		// Bookmarks, SETUP_ROUTE and "open /setup" agent instructions all still
		// exist. They must land on the wizard, not on a dead route and not on a
		// second copy of it.
		await gotoShellReady(page, '/setup');
		await expectWizard(page);
		// One wizard on screen, not two.
		await expect(page.getByRole('heading', { name: 'First-run setup' })).toHaveCount(1);
	});

	test('the detect step always offers three enabled ways forward', async ({ page }) => {
		// THE regression this suite exists for: a tester met a detect step whose
		// only enabled control was one he did not recognise as an escape. None
		// of these three is gated on what detection found.
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		// The pointer stays where 'Get started' was, and a detect-step button can
		// render under it. Chromium (the Electron shell) then fires pointerover,
		// and the hover tooltip parks `title` on `data-tip` while it shows
		// (single-hover-tooltip.ts); WebKit does not. The assertions below are
		// about the title at rest, so take the pointer off the dialog first.
		await page.mouse.move(0, 0);

		for (const label of ESCAPE_LABELS) {
			const button = dialog.getByRole('button', { name: label, exact: true });
			await expect(button, `${label} must be on screen`).toBeVisible();
			await expect(button, `${label} must never be disabled`).toBeEnabled();
			await expect(button).toHaveAttribute('title', /.+/);
			await expect(button).not.toHaveAttribute('title', /\/api\/v1\/setup\//);
			await expect(button).toHaveAttribute('data-agent-endpoint', /\/api\/v1\/setup\//);
		}
	});

	test('default setup copy hides internals from operators', async ({ page }) => {
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		const text = await dialog.innerText();
		expect(text).not.toMatch(/\/api\/v1\//);
		expect(text).not.toMatch(/rekordbox_not_found/);
		expect(text).not.toMatch(/OPENROUTER_API_KEY/);
		expect(text).not.toMatch(/pyrekordbox/);
		expect(text).not.toMatch(/^\/Users\//m);

		const assistantConfigured = await page.evaluate(async () => {
			const response = await fetch('/api/v1/assistant/status');
			const body = (await response.json()) as { configured: boolean };
			return body.configured === true;
		});
		if (assistantConfigured) {
			await expect(page.locator('.assistant-sidebar')).toBeVisible();
		} else {
			await expect(page.locator('.assistant-sidebar')).toHaveCount(0);
		}
	});

	test('detection reports itself honestly, in the right colour', async ({ page }) => {
		// Real data both ways. Under the webkit artifact config the engine's
		// HOME is a sandbox, so rekordbox genuinely is not there; under vite it
		// is the lane engine on a machine that has it.
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await dialog.getByRole('radio', { name: 'A rekordbox collection on this machine' }).check();

		// The scanning state must resolve into a verdict, never stick.
		await expect(dialog.locator('.probes li').first()).toBeVisible();

		const fatal = await fatalBlockers(page);
		const continueButton = dialog.getByRole('button', { name: 'Continue', exact: true });

		if (fatal.length === 0) {
			await expect(continueButton).toBeEnabled();
			await expect(dialog.locator('.why')).toHaveCount(0);
			return;
		}

		// A fatal blocker: red, announced, and the reason is ON SCREEN rather
		// than hidden in a hover title.
		const alert = dialog.locator('p.fatal[role="alert"]').first();
		await expect(alert).toBeVisible();
		await expect(alert).toHaveCSS('color', 'rgb(255, 90, 90)');
		await expect(continueButton).toBeDisabled();
		const why = dialog.locator('.why');
		await expect(why).toBeVisible();
		await expect(why).toContainText('Continue is not available');
		await expect(why).toContainText('choose a folder instead, or use Continue without importing at the top');
		// The probe line that is the REASON is red too, not plain prose.
		await expect(dialog.locator('.probes li.danger').first()).toHaveCSS(
			'color',
			'rgb(255, 90, 90)'
		);
	});

	test('the overlay minimises to a chip and comes back', async ({ page }) => {
		// A 10,000-track import must not hold the whole screen hostage, and the
		// chip must reopen the SAME wizard rather than restart it.
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await expect(dialog.locator('.steps .step.current')).toContainText('Find your music');

		await dialog.getByRole('button', { name: 'Minimise' }).click();
		await expect(setupDialog(page)).toHaveCount(0);
		const chip = page.locator('.su-chip');
		await expect(chip).toBeVisible();
		// The performance UI is fully usable behind the chip.
		await expect(page.locator('.perf-root').first()).toBeVisible();

		await chip.click();
		await expect(setupDialog(page)).toBeVisible();
		// Same step, not a restart.
		await expect(setupDialog(page).locator('.steps .step.current')).toContainText(
			'Find your music'
		);
	});

	test('STANDALONE-08: rekordbox detection alone does not opt in or import', async ({
		page
	}) => {
		// Mutation guard: reverting the initial source to rekordbox must fail here.
		const importPosts: string[] = [];
		page.on('request', (request) => {
			if (request.method() === 'POST' && request.url().includes('/api/v1/setup/import')) {
				importPosts.push(request.url());
			}
		});

		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();

		const rekordboxRadio = dialog.getByRole('radio', {
			name: 'A rekordbox collection on this machine'
		});
		const folderRadio = dialog.getByRole('radio', { name: /folder of audio files/ });
		await expect(rekordboxRadio).not.toBeChecked();
		await expect(folderRadio).not.toBeChecked();
		await expect(importPosts).toEqual([]);

		const continueButton = dialog.getByRole('button', { name: 'Continue', exact: true });
		await expect(continueButton).toBeDisabled();
		// #2590: the visible reason is a plain sentence; the raw refusal an agent
		// reads stays on the button.
		await expect(dialog.locator('.why')).toContainText('Choose where your music comes from first.');
		await expect(continueButton).toHaveAttribute('data-agent-refusal', /choose an import source/);

		await rekordboxRadio.check();
		await expect(rekordboxRadio).toBeChecked();
		await expect(dialog.locator('.probes li').first()).toBeVisible();
		await expect(importPosts).toEqual([]);
		await expect(dialog.locator('.steps .step.current')).toContainText('Find your music');

		const fatal = await fatalBlockers(page);
		if (fatal.length === 0) {
			await expect(continueButton).toBeEnabled();
			await continueButton.click();
			await expect(dialog.locator('.steps .step.current')).toContainText('Confirm the import');
		}
	});

	test('STANDALONE-08: declining import completes setup and is not re-offered', async ({
		page
	}) => {
		// Mutation guard: making dismissed-empty libraries reopen must fail here.
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await dialog
			.getByRole('button', { name: 'Continue without importing', exact: true })
			.click();

		await expect(setupDialog(page)).toHaveCount(0);
		await expect(page.locator('.perf-root').first()).toBeVisible();

		const statusAfterDismiss = await page.evaluate(async () => {
			const response = await fetch('/api/v1/setup/status');
			return (await response.json()) as { dismissed: boolean; should_show_wizard: boolean };
		});
		expect(statusAfterDismiss.dismissed).toBe(true);
		expect(statusAfterDismiss.should_show_wizard).toBe(false);

		await page.reload();
		await page.waitForFunction(
			() => typeof (window as unknown as { __mdtPerfLog?: unknown }).__mdtPerfLog === 'function',
			undefined,
			{ timeout: 30_000 }
		);
		await expect(setupDialog(page)).toHaveCount(0);

		// Re-arm for the next test.
		await page.keyboard.press(SETTINGS_CHORD);
		await runSetupButton(page).click();
		await expectWizard(page);
	});

	test('continuing without importing closes into an honest empty state', async ({ page }) => {
		// the maintainer's directive: a next step must ALWAYS be available. The last
		// resort is leaving, and leaving must not be silent.
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await dialog
			.getByRole('button', { name: 'Continue without importing', exact: true })
			.click();

		await expect(setupDialog(page)).toHaveCount(0);
		await expect(page.locator('.perf-root').first()).toBeVisible();

		const dismissed = await page.evaluate(async () => {
			const response = await fetch('/api/v1/setup/status');
			return ((await response.json()) as { dismissed: boolean }).dismissed;
		});
		expect(dismissed, 'the dismissal is engine-side, not a tab-local flag').toBe(true);

		// Re-openable, always: put it back so the next test starts clean.
		await page.keyboard.press(SETTINGS_CHORD);
		await runSetupButton(page).click();
		await expectWizard(page);
	});

	test('the folder path placeholder reads as a hint, not a pre-filled value', async ({
		page
	}) => {
		await gotoShellReady(page, '/setup');
		const dialog = setupDialog(page);
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Get started' }).click();
		await dialog
			.getByRole('button', { name: 'Choose a folder instead', exact: true })
			.click();

		const folderInput = dialog.getByRole('textbox', { name: 'Folder to import' });
		await expect(folderInput).toBeVisible();
		await expect(folderInput).toHaveValue('');

		const placeholderStyle = await folderInput.evaluate((el) => {
			const style = window.getComputedStyle(el, '::placeholder');
			return {
				fontStyle: style.fontStyle,
				opacity: Number.parseFloat(style.opacity),
				color: style.color
			};
		});
		expect(placeholderStyle.fontStyle).toBe('italic');
		expect(placeholderStyle.opacity).toBeLessThan(1);

		const emptyScreenshot = await folderInput.screenshot();

		await folderInput.fill('/Users/you/Music');
		await folderInput.blur();
		await expect(folderInput).toHaveValue('/Users/you/Music');

		const typedStyle = await folderInput.evaluate((el) => {
			const style = window.getComputedStyle(el);
			return {
				fontStyle: style.fontStyle,
				opacity: Number.parseFloat(style.opacity),
				color: style.color
			};
		});
		expect(typedStyle.fontStyle).not.toBe('italic');
		expect(typedStyle.opacity).toBe(1);

		// The value lands before the glyphs do. A single screenshot here catches
		// whatever frame the compositor happened to have up, which on a loaded
		// runner is still the empty one -- so wait for the typed state to PAINT
		// differently rather than asserting against one arbitrary frame.
		await expect
			.poll(async () => (await folderInput.screenshot()).equals(emptyScreenshot), {
				message: 'the typed value must render differently from the italic placeholder'
			})
			.toBe(false);
	});

	// requirement: INSTALL-29
	// [if] user opens foldout [then] url link and copy controls work, [else stop].
	test('the build identity chip states this app address in its foldout', async ({
		page,
		context,
		browserName
	}) => {
		// The reason the chip moved into the tray at all: a tester could not
		// find the packaged app's URL, because the engine binds an ephemeral
		// port and nothing on screen said which one.
		// Spend PERFMODE-11's cold-open redirect first: otherwise it can land
		// AFTER the chip is expanded, swapping the shell tray's chip for the
		// /performance one (collapsed) mid-test; support/boot-landing.ts.
		await spendBootLanding(page);
		await gotoShellReady(page, '/');
		const chip = page.locator('.build-identity');
		await expect(chip).toBeVisible();
		await chip.getByRole('button').first().click();
		const urlLink = chip.locator('a.url');
		await expect(urlLink).toBeVisible();
		await expect(urlLink).toHaveAttribute('href', /^https?:\/\//);
		await expect(urlLink).toHaveAttribute('target', '_blank');
		const href = await urlLink.getAttribute('href');
		if (href === null) throw new Error('the build identity url link lost its href after it was asserted');
		// Bounded on purpose. Twice on Mon 28 Sep 2026 (runs 36393773779 and
		// 36415901881, both on agbox2) WebKit took this click, focused the link
		// and opened no tab at all: no page event and no request for the URL.
		// An unbounded wait spent the whole test budget and reported only
		// "Test timeout", which says nothing about which step failed.
		const pagePromise = context.waitForEvent('page', { timeout: NEW_TAB_TIMEOUT_MS });
		await urlLink.click();
		const engineTab = await pagePromise.catch(async (cause: unknown) => {
			const focused = await page.evaluate(() => document.activeElement?.outerHTML.slice(0, 160) ?? 'nothing');
			throw new Error(
				`clicking the build identity url link opened no tab within ${NEW_TAB_TIMEOUT_MS} ms ` +
					`on ${browserName} (focus after the click: ${focused})`,
				{ cause }
			);
		});
		await engineTab.waitForLoadState('domcontentloaded');
		expect(engineTab.url().replace(/\/$/, '')).toBe(href.replace(/\/$/, ''));
		await engineTab.close();
		await expect(chip.getByRole('button', { name: 'copy all details' })).toBeVisible();
		const copyIcon = chip.getByRole('button', { name: 'Copy build identity to clipboard' });
		await expect(copyIcon).toBeVisible();
		// 'clipboard-read' and 'clipboard-write' are Chromium permission names.
		// WebKit rejects the grant outright ("Unknown permission:
		// clipboard-write"), and this spec also runs under the webkit artifact
		// config, so the grant and the read-back are Chromium-only. Both
		// browsers still assert the copy itself: the chip reports 'copied all
		// details' only after `navigator.clipboard.writeText` resolved.
		const readsClipboard = browserName === 'chromium';
		if (readsClipboard) await context.grantPermissions(['clipboard-read', 'clipboard-write']);
		const copyAll = chip.getByRole('button', { name: 'copy all details' });
		await copyAll.click();
		await expect(chip.getByText('copied all details', { exact: true })).toBeVisible();
		if (readsClipboard) {
			// Copy AGAIN on every poll: the engine identity arrives from
			// GET /api/v1/build-info after the chip mounts, and a copy taken
			// before it lands says "still reading" with no git_sha. Re-reading a
			// clipboard nothing rewrites can never see it arrive.
			await expect
				.poll(async () => {
					await copyAll.click();
					return page.evaluate(() => navigator.clipboard.readText());
				}, {
					timeout: 30_000,
					message: 'the copied report must carry the engine git_sha once GET /api/v1/build-info lands'
				})
				.toMatch(/git_sha:/);
		}
		await copyIcon.click();
		await expect(chip.getByText('copied all details', { exact: true })).toBeVisible();
		if (readsClipboard) {
			await expect
				.poll(async () => {
					await copyIcon.click();
					return page.evaluate(() => navigator.clipboard.readText());
				}, {
					timeout: 30_000,
					message: 'the clipboard icon must copy the full build identity report'
				})
				.toMatch(/git_sha:/);
		}
	});
});
