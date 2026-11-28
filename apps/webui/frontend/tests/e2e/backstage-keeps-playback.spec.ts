// requirement: PERFMODE-16116
// [if] a deck plays in Gig and the app visits a backstage page and comes back in-app
// [then] the deck never stopped, its position advanced across the visit, and Gig adopted
//   the live deck on return [⛔️ if the visit stopped the music, the PERFMODE-14 teardown
//   ran on a backstage exit]

import { expect, test, type Page } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fixtureManifestExists, primaryFixtureStableId } from './support/fixture-manifest';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const DATA_DIR = process.env.MDT_DATA_DIR ?? join(REPOSITORY_ROOT, 'data');
const MANIFEST_PATH = join(DATA_DIR, 'fixture-manifest.json');
const HAS_MANIFEST = fixtureManifestExists(MANIFEST_PATH);
const FIXTURE_STABLE_ID = HAS_MANIFEST ? primaryFixtureStableId(MANIFEST_PATH) : '';

/** A client-side navigation through an anchor click, the way every in-app link travels,
 * so the document (and the engine singleton) survives. */
async function _navigateInApp(page: Page, pathname: string): Promise<void> {
	await page.evaluate((href) => {
		const anchor = document.createElement('a');
		anchor.href = href;
		document.body.appendChild(anchor);
		anchor.click();
		anchor.remove();
	}, pathname);
	await page.waitForURL((url) => url.pathname === pathname);
}

const _readDeck1 = (page: Page) =>
	page.evaluate(() => {
		const deck = window.musicDjToolsPerformance?.query().decks[1];
		return deck === undefined
			? null
			: { playing: deck.playing, position_ms: deck.position_ms, stable_id: deck.stable_id };
	});

test('a backstage visit keeps the Gig deck playing', async ({ page }) => {
	test.skip(!HAS_MANIFEST, 'fixture manifest required');

	await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await page.evaluate(async (stableId) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC missing');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: stableId });
		await ipc.dispatch({ type: 'play', deck: 1, playing: true });
	}, FIXTURE_STABLE_ID);
	await page.waitForFunction(
		(stableId) => {
			const deck = window.musicDjToolsPerformance?.query().decks[1];
			return deck?.stable_id === stableId && deck.playing === true;
		},
		FIXTURE_STABLE_ID,
		{ timeout: 20_000 }
	);
	const marker = await page.evaluate(
		() => ((window as unknown as { __bsMarker: number }).__bsMarker = 7)
	);
	const before = await _readDeck1(page);
	expect(before?.playing).toBe(true);

	await _navigateInApp(page, '/pairings');
	await page.waitForTimeout(3_000);
	await _navigateInApp(page, '/performance');

	expect(
		await page.evaluate(() => (window as unknown as { __bsMarker?: number }).__bsMarker),
		'if the marker is gone then the return reloaded the page and this test proves nothing'
	).toBe(marker);
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	const after = await _readDeck1(page);
	expect(after?.stable_id, 'if null then the backstage visit unloaded the deck').toBe(
		FIXTURE_STABLE_ID
	);
	expect(after?.playing, 'if false then the backstage visit stopped the music').toBe(true);
	expect(
		after?.position_ms ?? -1,
		'if the position did not advance by about the 3 s spent backstage then playback paused during the visit'
	).toBeGreaterThan((before?.position_ms ?? 0) + 2_500);
	const stopKinds = await page.evaluate(() => {
		const read = (
			window as Window & { __mdtPerfLog?: () => readonly { kind: string; deck?: number }[] }
		).__mdtPerfLog;
		if (read === undefined) throw new Error('__mdtPerfLog missing');
		return read().filter((row) => row.kind === 'deck-stop').length;
	});
	expect(
		stopKinds,
		'if a deck-stop was logged then something stopped the deck during the visit'
	).toBe(0);
});
