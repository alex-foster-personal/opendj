import { expect, test } from '@playwright/test';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { autoplayChainFixture, fixtureManifestExists } from './support/fixture-manifest';

const REPOSITORY_ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const MANIFEST_PATH = join(
	process.env.MDT_DATA_DIR ?? join(REPOSITORY_ROOT, 'data'),
	'fixture-manifest.json'
);
// Was PLAYLIST = 'WFP2' + a hardcoded REAL_FLAWLESS_STABLE_ID, both rows from
// the maintainer's personal library. AutoPlay's real compatibility walk (Camelot
// distance <= 1, BPM ratio in phase-lock range) needs >1 real, non-null-key/
// BPM candidate to chart, which is exactly what --seed-autoplay-chain built:
// 3 mutually compatible tracks in their own playlist. The first member is
// the load-and-master source; AutoPlay charts the remaining two as its rank.
const HAS_MANIFEST = fixtureManifestExists(MANIFEST_PATH);
const { playlistName: PLAYLIST, stableIds: AUTOPLAY_CHAIN_STABLE_IDS } = HAS_MANIFEST
	? autoplayChainFixture(MANIFEST_PATH)
	: { playlistName: '', stableIds: [] as string[] };
const REAL_FLAWLESS_STABLE_ID = HAS_MANIFEST ? AUTOPLAY_CHAIN_STABLE_IDS[0] : '';
if (HAS_MANIFEST && (REAL_FLAWLESS_STABLE_ID === undefined || REAL_FLAWLESS_STABLE_ID === '')) {
	throw new Error(`fixture manifest at ${MANIFEST_PATH} has zero autoplay chain tracks`);
}

test('native browser sort IPC shares the real pane order and clears AutoPlay sorting', async ({
	page
}) => {
	test.setTimeout(120_000);
	test.skip(
		!HAS_MANIFEST,
		'real-library mode (PERFORMANCE_E2E_FIXTURE=0) builds no fixture manifest, so this spec has no generated track to identify; it runs in the default fixture mode'
	);
	await page.goto('/performance', { waitUntil: 'domcontentloaded' });
	await expect
		.poll(() => page.evaluate(() => window.musicDjToolsBrowserSort?.version ?? null), {
			timeout: 60_000
		})
		.toBe(1);
	await page.getByText(PLAYLIST, { exact: true }).click({ timeout: 90_000 });
	await expect(page.locator('[data-testid="track-row"]').first()).toBeVisible({ timeout: 60_000 });

	const query = () => page.evaluate(() => window.musicDjToolsBrowserSort?.query());
	const renderedIds = () =>
		page
			.locator('[data-testid="track-row"]')
			.evaluateAll((rows) => rows.map((row) => row.getAttribute('data-stable-id')));
	const natural = await query();
	expect(natural?.sort_key).toBeNull();
	expect(await renderedIds()).toEqual(
		natural?.visible_ids.slice(0, await page.locator('[data-testid="track-row"]').count())
	);
	const autoPlayToggle = page.getByRole('button', { name: 'AutoPlay', exact: true });
	if ((await autoPlayToggle.getAttribute('aria-pressed')) !== 'true') {
		await autoPlayToggle.focus();
		await page.keyboard.press('Enter');
	}
	await page.evaluate(async (stableId) => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) throw new Error('performance IPC is not installed');
		await ipc.dispatch({ type: 'load', deck: 1, stable_id: stableId });
		await ipc.dispatch({ type: 'master', deck: 1 });
		await ipc.dispatch({ type: 'play', deck: 1, playing: true });
	}, REAL_FLAWLESS_STABLE_ID);
	await expect.poll(() => page.locator('.ap-rank').count()).toBeGreaterThan(1);

	const ascending = await page.evaluate(() => window.musicDjToolsBrowserSort?.sort('autoplay'));
	expect(ascending?.sort_key).toBe('autoplay');
	expect(ascending?.sort_dir).toBe(1);
	expect(await renderedIds()).toEqual(
		ascending?.visible_ids.slice(0, await page.locator('[data-testid="track-row"]').count())
	);
	const ranked = await page.locator('.ap-rank').allTextContents();
	const ranks = ranked.map((rank) => {
		const match = /^(\d+)↓$/.exec(rank.trim());
		if (match === null)
			throw new Error(`Unexpected rendered AutoPlay rank: ${JSON.stringify(rank)}`);
		return Number(match[1]);
	});
	expect(ranks.length).toBeGreaterThan(1);
	expect(ranks).toEqual(ranks.map((_, index) => index + 1));
	expect(ascending?.visible_ids).not.toEqual(natural?.visible_ids);
	await autoPlayToggle.focus();
	await page.keyboard.press('Enter');
	await expect.poll(query).toMatchObject({ sort_key: null, sort_dir: 1 });
	expect(await renderedIds()).toEqual(
		natural?.visible_ids.slice(0, await page.locator('[data-testid="track-row"]').count())
	);
	await expect(page.locator('button.autoplay-sort')).toHaveCount(0);

	const invalid = await page.evaluate(() => {
		try {
			window.musicDjToolsBrowserSort?.sort('not-a-sort-key');
			return null;
		} catch (error) {
			return error instanceof Error ? error.message : String(error);
		}
	});
	expect(invalid).toMatch(/unknown browser sort key/);

	// A route with no browser panel: `/` now mounts the same browser (LIBWS-01).
	await page.goto('/pairings', { waitUntil: 'domcontentloaded' });
	await expect
		.poll(() => page.evaluate(() => typeof window.musicDjToolsBrowserSort), { timeout: 30_000 })
		.toBe('undefined');
});
