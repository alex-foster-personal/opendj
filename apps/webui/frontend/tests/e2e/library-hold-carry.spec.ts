// requirement: PERFMODE-16122
// [if] Gig plays deck 1 and the app switches to Library in-app [then] the library preview plays the
//   same track from the deck's position (within 1.5 s) and the Gig engine is held, decks loaded
//   [⛔️ if the music stops or restarts from 0]
// [if] Gig is returned to inside the grace [then] deck 1 still holds its track with no reload and
//   plays on from about where the library had it [else stop]
// [if] the grace is 0 [then] the engine is released at once and an in-app return restores deck 1
//   from the kept configuration [else stop]
// requirement: CARRYLOAD-16490
// [if] Library is carrying Gig's master and another track is loaded to deck 2 from Library
//   [then] Gig opens with deck 1 still playing from about where the room was
//   [⛔️ if deck 1 comes back paused or rewound to where Gig was left]

import { expect, test, type Page } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fixtureManifestExists, primaryFixtureStableId } from './support/fixture-manifest';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const DATA_DIR = process.env.MDT_DATA_DIR ?? join(REPOSITORY_ROOT, 'data');
const MANIFEST_PATH = join(DATA_DIR, 'fixture-manifest.json');
const HAS_MANIFEST = fixtureManifestExists(MANIFEST_PATH);
const FIXTURE_STABLE_ID = HAS_MANIFEST ? primaryFixtureStableId(MANIFEST_PATH) : '';
/** The switch may pause for decode; it must not jump. */
const CONTINUITY_TOLERANCE_MS = 1_500;

async function _playDeck1(page: Page, gigUrl: string): Promise<number> {
	await page.goto(gigUrl, { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.evaluate(async (stableId) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC missing');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: stableId });
		await ipc.dispatch({ type: 'seek', deck: 1, position_ms: 20_000, exact: true });
		await ipc.dispatch({ type: 'play', deck: 1, playing: true });
	}, FIXTURE_STABLE_ID);
	await page.waitForFunction(
		() => {
			const deck = window.musicDjToolsPerformance?.query().decks[1];
			return deck?.playing === true && deck.position_ms > 21_000;
		},
		undefined,
		{ timeout: 20_000 }
	);
	return page.evaluate(() => window.musicDjToolsPerformance?.query().decks[1].position_ms ?? -1);
}

/** The Player card's text also says "library", so the card is picked by its href. */
/** Returns deck 1's position as the exit is confirmed: the set plays on while the modal is open. */
async function _switchMode(page: Page, pathname: '/'): Promise<number> {
	const picker = page.locator('details.mode-picker');
	await picker.locator('summary[aria-label="Choose app mode"]').click();
	await picker.locator(`a.mode-card[data-testid="mode-card"][href="${pathname}"]`).click();
	// GIGLEAVE-16473: a playing Gig asks first; "Go to Library" is this test's exit.
	await page.getByTestId('gig-leave-go').waitFor();
	const leftAt = await page.evaluate(
		() => window.musicDjToolsPerformance?.query().decks[1].position_ms ?? -1
	);
	await page.getByTestId('gig-leave-go').click();
	await page.waitForURL((url) => url.pathname === pathname);
	return leftAt;
}

async function _returnToGigInApp(page: Page): Promise<void> {
	await page.locator('details.mode-picker summary[aria-label="Choose app mode"]').click();
	await page
		.locator('details.mode-picker a.mode-card[data-testid="mode-card"][href="/performance"]')
		.click();
	await page.waitForURL((url) => url.pathname === '/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
}

const _readPreview = (page: Page) =>
	page.evaluate(() => window.musicDjToolsLibraryPreview?.query() ?? null);

test('Library continues the master track and a return inside the grace picks it back up', async ({
	page
}) => {
	test.skip(!HAS_MANIFEST, 'fixture manifest required');
	await _playDeck1(page, '/performance?muted=1&library_grace_ms=60000');

	const leftAt = await _switchMode(page, '/');
	await page.waitForFunction(
		(stableId) => {
			const preview = window.musicDjToolsLibraryPreview?.query();
			return preview?.stable_id === stableId && preview.status === 'playing';
		},
		FIXTURE_STABLE_ID,
		{ timeout: 20_000 }
	);
	const firstPreview = await _readPreview(page);
	expect(
		Math.abs((firstPreview?.position_ms ?? 0) - leftAt),
		'if far off then the library restarted or skipped the track instead of continuing it'
	).toBeLessThan(CONTINUITY_TOLERANCE_MS + 1_000);
	const held = await page.evaluate(() => window.musicDjToolsLibraryMode?.read_idle_probe());
	expect(held?.gig_hold.state).toBe('held');
	expect(held?.deck_pcm_bytes, 'the held engine keeps deck 1 decoded').toBeGreaterThan(0);

	await page.waitForTimeout(2_000);
	const previewBeforeReturn = (await _readPreview(page))?.position_ms ?? 0;
	await _returnToGigInApp(page);
	await page.waitForFunction(
		() => window.musicDjToolsPerformance?.query().decks[1].playing === true,
		undefined,
		{
			timeout: 20_000
		}
	);
	const back = await page.evaluate(() => window.musicDjToolsPerformance?.query().decks[1]);
	expect(back?.stable_id).toBe(FIXTURE_STABLE_ID);
	expect(
		back?.position_ms ?? 0,
		'if behind the library position then the deck resumed from where Gig was left, not where the room was'
	).toBeGreaterThan(previewBeforeReturn - CONTINUITY_TOLERANCE_MS);
	expect(await _readPreview(page).then((p) => p?.status ?? 'idle')).not.toBe('playing');
});

test('after the grace the engine is released and a return restores deck 1 from the kept config', async ({
	page
}) => {
	test.skip(!HAS_MANIFEST, 'fixture manifest required');
	await _playDeck1(page, '/performance?muted=1&library_grace_ms=0');

	await _switchMode(page, '/');
	await page.waitForFunction(() => window.__mdtLibraryModeIdle === true);
	const released = await page.evaluate(() => window.musicDjToolsLibraryMode?.read_idle_probe());
	expect(released?.gig_hold.state).toBe('released');
	expect(
		released?.audio_context_count,
		'only the library preview context may remain'
	).toBeLessThanOrEqual(1);
	expect(released?.deck_pcm_bytes).toBe(0);

	await _returnToGigInApp(page);
	await page.waitForFunction(
		(stableId) => window.musicDjToolsPerformance?.query().decks[1].stable_id === stableId,
		FIXTURE_STABLE_ID,
		{ timeout: 30_000 }
	);
});

test('Load to deck from Library keeps the carried master playing on its deck', async ({ page }) => {
	test.skip(!HAS_MANIFEST, 'fixture manifest required');
	await _playDeck1(page, '/performance?muted=1&library_grace_ms=60000');
	await _switchMode(page, '/');
	await page.waitForFunction(
		(stableId) => {
			const preview = window.musicDjToolsLibraryPreview?.query();
			return preview?.stable_id === stableId && preview.status === 'playing';
		},
		FIXTURE_STABLE_ID,
		{ timeout: 20_000 }
	);
	await page.waitForTimeout(2_000);
	const roomAt = (await _readPreview(page))?.position_ms ?? 0;

	const row = page.locator('[data-testid="track-row"]').first();
	await expect(row).toBeVisible({ timeout: 30_000 });
	await row.locator('td.c-title').click({ button: 'right' });
	await page.getByTestId('context-menu-load-deck-2').click();
	await page.waitForURL((url) => url.pathname === '/performance');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.waitForFunction(
		() => window.musicDjToolsPerformance?.query().decks[1].playing === true,
		undefined,
		{ timeout: 20_000 }
	);
	const master = await page.evaluate(() => window.musicDjToolsPerformance?.query().decks[1]);
	expect(master?.stable_id).toBe(FIXTURE_STABLE_ID);
	expect(
		master?.position_ms ?? 0,
		'if behind the room position then the load rewound the master to where Gig was left'
	).toBeGreaterThan(roomAt - CONTINUITY_TOLERANCE_MS);
});
