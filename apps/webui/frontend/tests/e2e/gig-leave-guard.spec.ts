// requirement: GIGLEAVE-16473
// [if] a deck is playing and Library is picked [then] the leave modal shows and Enter returns to Gig
//   with the deck still playing [else stop]
// [if] "keep the set playing" is picked [then] the deck plays on in Library, a green RETURN TO GIG
//   is in the top bar, and Esc returns to the live deck [else stop]
// [if] no deck is playing [then] Library opens with no modal [else stop]

import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { appendEmptyRescueSnapshot } from './support/rescue-snapshot';

// The root harness builds a disposable library, without a manifest. Read the
// ingested track through the same API the browser uses; missing audio must fail.
// Cold Vite compilation plus the continuous-playback observation needs more
// than the root suite's 30 s default on a shared host.
test.setTimeout(60_000);
let fixtureStableId: string;
test.beforeEach(async ({ page, request }) => {
	// The optional Gig-helper onboarding dialog is unrelated to leaving a set.
	const prefs = await request.put('/api/v1/ui-prefs', { data: { gig_helper: 'off' } });
	expect(prefs.ok()).toBe(true);
	await page.addInitScript(() => {
		localStorage.setItem(
			'mdt.rb.ui-prefs.v1',
			JSON.stringify({ hide_broken_links: false, gig_helper: 'off' })
		);
	});
	await appendEmptyRescueSnapshot(request);
	const response = await request.get('/api/v1/tracks?limit=1&available=true');
	expect(response.ok()).toBe(true);
	const { items } = (await response.json()) as {
		items: Array<{ stable_id: string; file_exists: boolean }>;
	};
	expect(items[0]?.file_exists, 'a real playable fixture track is required').toBe(true);
	fixtureStableId = items[0].stable_id;
});

async function _latestLoadedSnapshot(request: APIRequestContext): Promise<{
	id: string;
	captured_at_ms: number;
} | null> {
	const response = await request.get('/api/v1/rescue/snapshots');
	expect(response.ok()).toBe(true);
	const { snapshots } = (await response.json()) as {
		snapshots: Array<{ id: string; captured_at_ms: number; deck_count_loaded: number }>;
	};
	return snapshots[0]?.deck_count_loaded > 0 ? snapshots[0] : null;
}

async function _loadDeck1(page: Page, play: boolean): Promise<void> {
	await page.goto('/performance?context=practice&muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	// Rescue writing is Gig-posture only, and choosing the Gig mode sets it
	// (MODES-SAT5). The real menu click also supplies Chromium's user
	// activation before audio commands.
	const picker = page.locator('details.mode-picker');
	await picker.locator('summary[aria-label="Choose app mode"]').click();
	await picker.locator('a.mode-card[data-testid="mode-card"][href="/performance"]').click();
	await page.waitForURL((url) => url.pathname === '/performance' && url.search === '');
	// Practice and Gig share a route, so only the pick itself can close the menu.
	await expect(picker, 'choosing a mode closes the menu').not.toHaveAttribute('open');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.evaluate(
		async ({ stableId, play }) => {
			const ipc = window.musicDjToolsPerformance;
			if (ipc === undefined) throw new Error('performance IPC missing');
			await ipc.dispatch({ type: 'load', deck: 1, stable_id: stableId });
			if (play) await ipc.dispatch({ type: 'play', deck: 1, playing: true });
		},
		{ stableId: fixtureStableId, play }
	);
	await page.waitForFunction(
		({ stableId, play }) => {
			const deck = window.musicDjToolsPerformance?.query().decks[1];
			return deck?.stable_id === stableId && deck.playing === play;
		},
		{ stableId: fixtureStableId, play },
		{ timeout: 20_000 }
	);
}

async function _pickLibrary(page: Page): Promise<void> {
	const picker = page.locator('details.mode-picker');
	await picker.locator('summary[aria-label="Choose app mode"]').click();
	await picker.locator('a.mode-card[data-testid="mode-card"][href="/"]').click();
}

const _deck1 = (page: Page) =>
	page.evaluate(() => {
		const deck = window.musicDjToolsPerformance?.query().decks[1];
		return deck === undefined
			? null
			: { stable_id: deck.stable_id, playing: deck.playing, position_ms: deck.position_ms };
	});

test('Enter on the leave modal keeps Gig and the set playing', async ({ page }) => {
	await _loadDeck1(page, true);
	await _pickLibrary(page);
	await expect(page.getByTestId('gig-leave-modal')).toBeVisible();
	await expect(page.getByTestId('gig-leave-modal')).toContainText('stops every deck');
	await expect(page.getByTestId('gig-leave-return')).toBeFocused();
	const before = await _deck1(page);
	await page.keyboard.press('Enter');
	await expect(page.getByTestId('gig-leave-modal')).toHaveCount(0);
	expect(new URL(page.url()).pathname).toBe('/performance');
	await page.waitForTimeout(1_000);
	const after = await _deck1(page);
	expect(after?.playing, 'if false then answering the modal stopped the music').toBe(true);
	expect(after?.position_ms ?? 0).toBeGreaterThan((before?.position_ms ?? 0) + 500);
});

for (const returnVia of ['button', 'Escape'] as const) {
	test(`keep the set playing returns via ${returnVia} without replaying a rescue snapshot`, async ({
		page,
		request
	}) => {
		await _loadDeck1(page, true);
		// The writer installs only after initial rescue restore settles. Wait for
		// its real output before setting the mixer value this return must preserve.
		await expect.poll(() => _latestLoadedSnapshot(request), { timeout: 15_000 }).not.toBeNull();
		await page.evaluate(async () => {
			await window.musicDjToolsPerformance!.dispatch({ type: 'crossfader', value: 0.37 });
			(window as unknown as { __glMarker: number }).__glMarker = 9;
		});
		expect(
			await page.evaluate(() => window.musicDjToolsPerformance!.query().mixer.crossfader)
		).toBeCloseTo(0.37);
		await _pickLibrary(page);
		await page.getByTestId('gig-leave-keep').click();
		await page.waitForURL((url) => url.pathname === '/');
		const back = page.getByTestId('return-to-gig');
		await expect(back).toBeVisible();
		expect(await page.evaluate(() => window.musicDjToolsGigLeave?.read().kept_playing)).toBe(true);
		const probe = await page.evaluate(() => window.musicDjToolsLibraryMode?.read_idle_probe());
		expect(probe?.deck_pcm_bytes, 'the kept set retains its decoded audio').toBeGreaterThan(0);
		const saved = await _latestLoadedSnapshot(request);
		expect(saved).not.toBeNull();
		const planResponse = await request.post('/api/v1/rescue/restore', {
			data: { play: true, snapshot_id: saved!.id }
		});
		expect(planResponse.ok()).toBe(true);
		const plan = (await planResponse.json()) as {
			mode: string;
			payload: { decks: { 1: { stable_id: string; position_ms: number } } };
		};
		expect(plan.mode).toBe('play');
		expect(plan.payload.decks[1].stable_id).toBe(fixtureStableId);
		// The parked writer is stopped. Separate live playback from its saved point
		// far enough that replaying the snapshot causes a detectable rewind.
		await page.waitForTimeout(4_000);
		let restoreRequests = 0;
		page.on('request', (req) => {
			if (req.method() === 'POST' && new URL(req.url()).pathname === '/api/v1/rescue/restore') {
				restoreRequests += 1;
			}
		});
		const returnedAt = Date.now();
		if (returnVia === 'button') {
			await back.click();
		} else if (returnVia === 'Escape') {
			await page.locator('body').click({ position: { x: 1, y: 1 } });
			await page.keyboard.press('Escape');
		}
		await page.waitForURL((url) => url.pathname === '/performance');
		expect(
			await page.evaluate(() => (window as unknown as { __glMarker?: number }).__glMarker),
			'the return must preserve the document'
		).toBe(9);
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		let previousPosition = plan.payload.decks[1].position_ms + 2_000;
		const firstPosition = (await _deck1(page))?.position_ms ?? 0;
		// Observe beyond IPC publication and a full rescue writer cadence. Every
		// sample must retain identity, playback, position continuity and the mixer.
		for (let sample = 0; sample < 8; sample += 1) {
			const deck = await _deck1(page);
			expect(deck?.stable_id).toBe(fixtureStableId);
			expect(deck?.playing).toBe(true);
			expect(deck?.position_ms ?? 0).toBeGreaterThan(previousPosition - 250);
			previousPosition = deck!.position_ms;
			expect(
				await page.evaluate(() => window.musicDjToolsPerformance!.query().mixer.crossfader)
			).toBeCloseTo(0.37);
			await page.waitForTimeout(500);
		}
		expect(previousPosition).toBeGreaterThan(firstPosition + 2_000);
		await expect
			.poll(async () => (await _latestLoadedSnapshot(request))?.captured_at_ms ?? 0)
			.toBeGreaterThan(returnedAt);
		expect(restoreRequests, 'a live return must never request rescue restoration').toBe(0);
		expect(await page.evaluate(() => window.musicDjToolsGigLeave?.read().kept_playing)).toBe(false);
	});
}

test('with nothing playing Library opens without asking', async ({ page }) => {
	await _loadDeck1(page, false);
	await _pickLibrary(page);
	await page.waitForURL((url) => url.pathname === '/');
	await expect(page.getByTestId('gig-leave-modal')).toHaveCount(0);
});
