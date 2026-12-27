// requirement: TRACKIFY-16472
// [if] the mouse moves on Play [then] both hints show; a playlist opens tracks and the player moves up; a click on the player hides both, [else stop].
// [if] a track is picked from a playlist [then] it plays (real decode) and up next lists what follows, [else stop].
// [if] a track ends [then] the planned next track starts without a stall (#3974 scenario), [else stop].
// Real engine daemon and fixture library throughout: every row comes from the
// production playlist routes, every load runs the real decoder.

import { expect, test, type Page } from '@playwright/test';

async function openPlay(page: Page): Promise<void> {
	await page.goto('/music-player?muted=1', { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsTrackify?.version === 1);
	// Autoplay starts on its own; stop it so the pick below is the one that plays.
	await page.evaluate(() => window.musicDjToolsTrackify!.toggle_autoplay(false, true));
}

async function deck(
	page: Page
): Promise<{ stable_id: string | null; playing: boolean; duration_ms: number | null }> {
	return page.evaluate(() => window.musicDjToolsTrackify!.query().deck);
}

test('hints, drawers and a picked track playing from All Tracks', async ({ page }) => {
	test.setTimeout(120_000);
	await openPlay(page);
	await expect(page.getByTestId('trackify-hint-playlists')).toHaveCount(0);

	await page.mouse.move(300, 300);
	await page.mouse.move(320, 310);
	await expect(page.getByTestId('trackify-hint-playlists')).toBeVisible();
	await expect(page.getByTestId('trackify-hint-tracks')).toBeVisible();

	const playerBefore = await page.getByTestId('trackify-player-slot').boundingBox();
	await page.getByTestId('trackify-hint-playlists').click();
	await expect(page.getByTestId('trackify-playlists-drawer')).toBeVisible();
	await page.getByTestId('playlist-all-tracks').click();
	const tracks = page.getByTestId('trackify-tracks-drawer');
	await expect(tracks).toBeVisible();
	const firstRow = tracks.getByTestId('trackify-track-row').first();
	await expect(firstRow).toBeVisible({ timeout: 30_000 });
	const playerAfter = await page.getByTestId('trackify-player-slot').boundingBox();
	expect(playerBefore).not.toBeNull();
	expect(playerAfter).not.toBeNull();
	expect(playerAfter!.height, 'the tracks drawer pushes the player up').toBeLessThan(
		playerBefore!.height - 50
	);

	const pickedId = await firstRow.getAttribute('data-stable-id');
	expect(pickedId).not.toBeNull();
	await firstRow.locator('button.pick').click();
	await expect
		.poll(async () => deck(page), { timeout: 30_000, message: 'the picked track loads and plays' })
		.toMatchObject({ stable_id: pickedId, playing: true });
	// The light player starts before the file's length is known.
	await expect.poll(async () => (await deck(page)).duration_ms ?? 0).toBeGreaterThan(0);
	const state = await page.evaluate(() => window.musicDjToolsTrackify!.query());
	expect(state.feed_scope).toBe('all_tracks');
	expect(state.up_next.length, 'up next lists what follows').toBeGreaterThan(0);
	await expect(page.getByTestId('trackify-up-next-row').first()).toBeVisible();

	await page.getByTestId('trackify-player-slot').click({ position: { x: 8, y: 8 } });
	await expect(page.getByTestId('trackify-playlists-drawer')).toHaveCount(0);
	await expect(page.getByTestId('trackify-tracks-drawer')).toHaveCount(0);
});

test('a queued track plays when the current one ends, with no stall', async ({ page }) => {
	test.setTimeout(150_000);
	await openPlay(page);
	await page.evaluate(() => window.musicDjToolsTrackify!.select_playlist('all'));
	const ids = await page.evaluate(() =>
		fetch('/api/v1/tracks?limit=5')
			.then((r) => r.json())
			.then((p) => (p.items as { stable_id: string }[]).map((i) => i.stable_id))
	);
	expect(ids.length, 'fixture library has at least two tracks').toBeGreaterThan(1);
	await page.evaluate((id) => window.musicDjToolsTrackify!.play_track(id), ids[0]);
	await page.evaluate(() => window.musicDjToolsTrackify!.toggle_autoplay(true, true));
	await expect
		.poll(async () => deck(page), { timeout: 30_000 })
		.toMatchObject({ stable_id: ids[0], playing: true });
	const queued = ids[ids.length - 1];
	const afterQueue = await page.evaluate(
		(id) => window.musicDjToolsTrackify!.queue_add(id),
		queued
	);
	expect(afterQueue.up_next[0]).toBe(queued);

	await expect.poll(async () => (await deck(page)).duration_ms ?? 0).toBeGreaterThan(0);
	const durationMs = (await deck(page)).duration_ms!;
	await page.evaluate(
		(position) => window.musicDjToolsTrackify!.seek(position),
		Math.max(0, durationMs - 1500)
	);
	await expect
		.poll(async () => deck(page), {
			timeout: 20_000,
			message: 'the queued track starts after the end'
		})
		.toMatchObject({ stable_id: queued, playing: true });
	expect((await page.evaluate(() => window.musicDjToolsTrackify!.query())).queue).toEqual([]);
});
