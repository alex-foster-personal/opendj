// requirement: TRACKIFY-13653, PERFMODE-15
// [if] Trackify route is opened from the mode chooser [then] the listening shell renders
// requirement: PERFMODE-16543
// [if] a Trackify load fails [then] exactly one toast shows, the skip toast (#4036)
//   [⛔️ if the light player's own failure toast shows as well, or none]
// [if] Player view is open [then] no Gig command session runs: it plays on the light player
// [if] an ordinary (non-Trackify) load fails [then] the engine toast still shows,
//   once, with the reason in its headline (pin a4898e22), and reports once, and
//   its message names the error code once
//   [⛔️ if the fix muted the engine toast for every caller]
// Everything here runs against the real engine daemon and fixture library: the
// 404 is the production track route's, and each report is read back from the
// production /api/v1/client-errors response, never fabricated.

import { expect, test } from '@playwright/test';

const MISSING_STABLE_ID = 'trackify-e2e-missing-stable-id';

type DeckLoadReport = { message: string; context: Record<string, unknown>; stored: boolean };
type ReportTracker = { deckLoad: DeckLoadReport[]; sent: number; answered: number };

const CLIENT_ERROR_QUEUE_KEY = 'music-dj-tools:client-errors:v1';

function _isClientErrorPost(request: import('@playwright/test').Request): boolean {
	return request.method() === 'POST' && request.url().includes('/api/v1/client-errors');
}

/** Every deck-load client-error report the page sends, with the real backend's answer. */
function _recordDeckLoadReports(page: import('@playwright/test').Page): ReportTracker {
	const tracker: ReportTracker = { deckLoad: [], sent: 0, answered: 0 };
	page.on('request', (request) => {
		if (_isClientErrorPost(request)) tracker.sent += 1;
	});
	page.on('response', async (response) => {
		const request = response.request();
		if (!_isClientErrorPost(request)) return;
		try {
			const body = request.postDataJSON() as { message: string; context?: Record<string, unknown> };
			if (body.context?.source !== 'deck-load') return;
			const answer = (await response.json()) as { stored?: boolean };
			tracker.deckLoad.push({
				message: body.message,
				context: body.context,
				stored: response.ok() && answer.stored === true
			});
		} finally {
			tracker.answered += 1;
		}
	});
	return tracker;
}

/**
 * Wait until reporting is QUIESCENT, so an exact count cannot pass on the first
 * report while a second is still on its way: the app's durable client-error
 * queue is empty (each row leaves it only after the server answered) and every
 * client-errors POST the page sent has been answered and recorded here. A
 * report is queued synchronously before the load promise rejects, so it cannot
 * slip in behind this check. A request that never answers fails the poll.
 */
async function _waitForReportQuiescence(
	page: import('@playwright/test').Page,
	tracker: ReportTracker
): Promise<void> {
	await expect
		.poll(
			async () => {
				const queued = await page.evaluate(
					(key) => (JSON.parse(localStorage.getItem(key) ?? '[]') as unknown[]).length,
					CLIENT_ERROR_QUEUE_KEY
				);
				return queued === 0 && tracker.sent === tracker.answered;
			},
			{ message: 'client-error reporting never went quiet' }
		)
		.toBe(true);
}

/** Record every toast added from now on, so one that expires before the assertion still counts. */
async function _recordAddedToasts(page: import('@playwright/test').Page): Promise<void> {
	await page.evaluate(() => {
		const added: string[] = [];
		(window as unknown as { __toastsAdded: string[] }).__toastsAdded = added;
		new MutationObserver((records) => {
			for (const record of records) {
				for (const node of record.addedNodes) {
					if (node instanceof HTMLElement && node.matches('[data-toast-id]'))
						added.push(node.textContent ?? '');
				}
			}
		}).observe(document.body, { childList: true, subtree: true });
	});
}

function _readAddedToasts(page: import('@playwright/test').Page): Promise<string[]> {
	return page.evaluate(() => (window as unknown as { __toastsAdded: string[] }).__toastsAdded);
}

async function _openTrackifyFromGig(page: import('@playwright/test').Page): Promise<void> {
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const picker = page.locator('details.mode-picker');
	await picker.locator('summary[aria-label="Choose app mode"]').click();
	await picker.locator('a.mode-card').filter({ hasText: 'Player' }).click();
	await page.waitForURL((url) => url.pathname === '/music-player');
	await expect(page.getByTestId('trackify-player')).toBeVisible();
	await page.waitForFunction(() => window.musicDjToolsTrackify?.version === 1);
}

test('mode chooser opens Trackify listening shell without gig chrome', async ({ page }) => {
	await _openTrackifyFromGig(page);
	await expect(page.getByTestId('trackify-position-bar')).toBeVisible();
	await expect(page.locator('canvas')).toHaveCount(0);
	await expect(page.getByTestId('mixer-stems-toggle')).toHaveCount(0);
	await expect(page.getByTestId('waveform-play-deck-1')).toHaveCount(0);
});

test('entering Trackify stamps uiPrefs app_mode to music-player', async ({ page }) => {
	await _openTrackifyFromGig(page);
	const appMode = await page.evaluate(() => {
		const raw = localStorage.getItem('mdt.rb.ui-prefs.v1');
		if (raw === null) throw new Error('ui prefs missing');
		const parsed = JSON.parse(raw) as { app_mode?: unknown };
		return parsed.app_mode;
	});
	expect(appMode).toBe('music-player');
});

test('position bar binds the light player duration_ms and position_ms after load', async ({
	page
}) => {
	test.setTimeout(120_000);
	await page.goto('/music-player?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsTrackify?.version === 1);
	const goodId = await page.evaluate(async () => {
		const response = await fetch('/api/v1/tracks?limit=1');
		if (!response.ok) throw new Error(`tracks list failed (${response.status})`);
		const payload = await response.json();
		const items = Array.isArray(payload.items) ? payload.items : [];
		if (items.length === 0) throw new Error('fixture library has no tracks');
		return items[0].stable_id as string;
	});
	await page.evaluate(async (stableId) => {
		const ipc = window.musicDjToolsTrackify;
		if (ipc === undefined) throw new Error('Trackify IPC missing');
		// PERFMODE-16543: Player starts no performance command session.
		if (window.musicDjToolsPerformance !== undefined)
			throw new Error('Player view must not start the Gig command session');
		ipc.toggle_autoplay(false, true);
		await ipc.e2e_force_load?.(stableId);
	}, goodId);
	await expect
		.poll(
			async () =>
				page.evaluate(() => {
					const deck = window.musicDjToolsTrackify?.query().deck;
					return deck?.duration_ms ?? 0;
				}),
			{ timeout: 30_000, message: 'loaded track should publish duration_ms' }
		)
		.toBeGreaterThan(0);
	const snapshot = await page.evaluate(() => {
		const deck = window.musicDjToolsTrackify!.query().deck;
		const fill = document.querySelector('[data-testid="trackify-position-bar"] .position-fill');
		return {
			positionMs: deck.position_ms ?? 0,
			durationMs: deck.duration_ms ?? 0,
			width: fill instanceof HTMLElement ? Number.parseFloat(fill.dataset.pct ?? '0') : 0
		};
	});
	const expectedPct = Math.min(100, Math.max(0, (snapshot.positionMs / snapshot.durationMs) * 100));
	expect(snapshot.width).toBeCloseTo(expectedPct, 0);
	await expect(page.getByTestId('trackify-position-bar')).toBeVisible();
	await expect(page.locator('.trackify-player .times span').nth(1)).not.toHaveText('-:--');
});

test('unmounting Trackify tears down Trackify IPC and leaves Gig deck 1 empty', async ({
	page
}) => {
	test.setTimeout(120_000);
	await page.goto('/music-player?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsTrackify?.version === 1);
	// PERFMODE-16543: Player plays on the light player, not on Gig deck 1.
	expect(await page.evaluate(() => window.musicDjToolsPerformance === undefined)).toBe(true);
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsTrackify === undefined);
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const deck = await page.evaluate(() => window.musicDjToolsPerformance!.query().decks[1]);
	expect(deck.playing).toBe(false);
	expect(deck.stable_id).toBe(null);
});

test('failed load skips to the next track with a dismissible toast within 2 s', async ({
	page
}) => {
	test.setTimeout(120_000);
	await _openTrackifyFromGig(page);
	const goodId = await page.evaluate(async () => {
		const response = await fetch('/api/v1/tracks?limit=1');
		if (!response.ok) throw new Error(`tracks list failed (${response.status})`);
		const payload = await response.json();
		const items = Array.isArray(payload.items) ? payload.items : [];
		if (items.length === 0) throw new Error('fixture library has no tracks');
		return items[0].stable_id as string;
	});
	await _recordAddedToasts(page);
	const startedAt = await page.evaluate(
		async ({ missingId, goodId }) => {
			const ipc = window.musicDjToolsTrackify;
			if (ipc?.e2e_prime_feed === undefined || ipc.e2e_force_load === undefined) {
				throw new Error('Trackify e2e hooks are unavailable');
			}
			ipc.toggle_autoplay(false, true);
			ipc.e2e_prime_feed([
				{
					stable_id: missingId,
					key: '8A',
					bpm: 124,
					file_exists: true,
					title: 'Missing',
					artist: 'E2E'
				},
				{
					stable_id: goodId,
					key: '8A',
					bpm: 124,
					file_exists: true,
					title: 'Good',
					artist: 'E2E'
				}
			]);
			const started = performance.now();
			await ipc.e2e_force_load(missingId);
			return started;
		},
		{ missingId: MISSING_STABLE_ID, goodId }
	);
	await expect(page.getByText(/Trackify: skipped track/)).toBeVisible({ timeout: 3_000 });
	const elapsedMs = await page.evaluate((started) => performance.now() - started, startedAt);
	expect(elapsedMs).toBeLessThan(2_000);
	await expect(page.locator('[data-toast-dismiss]').first()).toBeVisible();
	// #4036: the engine's own load-failure toast for Deck 1 used to
	// appear beside the skip toast. One failed load, one toast. Read from the
	// observer, not the live DOM: toHaveCount retries, and would pass once the
	// engine toast expired.
	const added = await _readAddedToasts(page);
	expect(added, `toasts added by one failed Trackify load: ${JSON.stringify(added)}`).toHaveLength(
		1
	);
	expect(added[0]).toMatch(/^Trackify: skipped track/);
	// PERFMODE-16543: Player loads on the light player, not a Gig deck, so a failed
	// load sends no deck-load report; the skip toast above is its one record.
	await page.waitForFunction(
		(goodId) => window.musicDjToolsTrackify?.query().deck.stable_id === goodId,
		goodId,
		{ timeout: 10_000 }
	);
	const after = await _readAddedToasts(page);
	expect(after, 'no second toast for the same failure after the advance').toHaveLength(1);
});

test('control: an ordinary failed load keeps the engine toast and reports once', async ({
	page
}) => {
	const toastLog: string[] = [];
	page.on('console', (message) => {
		if (message.text().startsWith('[perf-event] toast-error')) toastLog.push(message.text());
	});
	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const reports = _recordDeckLoadReports(page);
	await _recordAddedToasts(page);
	const rejected = await page.evaluate(async (missingId) => {
		try {
			await window.musicDjToolsPerformance?.dispatch({
				type: 'load',
				deck: 1,
				stable_id: missingId
			});
			return false;
		} catch {
			return true;
		}
	}, MISSING_STABLE_ID);
	expect(rejected, 'a load of an unknown stable_id must reject').toBe(true);
	await _waitForReportQuiescence(page, reports);
	expect(
		reports.deckLoad,
		'one failed load, one deck-load report on the real backend'
	).toHaveLength(1);
	expect(reports.deckLoad[0].stored).toBe(true);
	const added = await _readAddedToasts(page);
	expect(
		added.filter((text) => text.includes('This track is no longer in the library.')),
		`if the engine toast is muted for every caller then a Gig load fails silently, and the engine and the dispatcher must not both toast it (pin a4898e22): ${JSON.stringify(added)}`
	).toHaveLength(1);
	expect(
		added.filter((text) => text.includes('Performance command failed')),
		`the dispatcher must not toast a failure the engine already put on screen: ${JSON.stringify(added)}`
	).toHaveLength(0);
	const deckToast = toastLog.find((line) => line.includes('Deck 1 load failed - '));
	expect(deckToast, JSON.stringify(toastLog)).toBeDefined();
	expect(
		deckToast,
		'an RbApiError message already reads CODE: detail; the toast must not repeat the code'
	).not.toContain('TRACK_NOT_FOUND: TRACK_NOT_FOUND');
});
