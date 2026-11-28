// requirement: LIBWS-16583
// [if] the library on "/" (after the one-shot Gig redirect is spent) gets a click on a playlist
//   in the tree [then] the pane switches to that playlist and lists only its tracks
//   [⛔️ if the pane stays on All Tracks]
// [if] All Tracks is clicked after that [then] the pane lists the whole library again [else stop]
// [if] the click is refused for want of a command session [then] the console says so and this
//   spec fails on it [⛔️ if the refusal is silent]
import { expect, test, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

const TRACK_ROW = '[data-testid="track-row"]';
const PLAYLIST_ROW = '[data-testid="playlist-row"]';

let created: string[] = [];

async function _createPlaylist(page: Page, name: string, stableIds: string[]): Promise<string> {
	const create = await page.request.post('/api/v1/playlists', { data: { name } });
	expect(create.ok()).toBeTruthy();
	const id = (await create.json()).playlist_id as string;
	created.push(id);
	const add = await page.request.post(`/api/v1/playlists/${id}/items:add`, {
		data: { stable_ids: stableIds }
	});
	expect(add.ok()).toBeTruthy();
	return id;
}

test.beforeEach(async ({ page }) => {
	await spendBootLanding(page);
});

test.afterEach(async ({ page }) => {
	const ids = created;
	created = [];
	for (const id of ids) {
		const detail = await page.request.get(`/api/v1/playlists/${id}`);
		const etag = detail.ok() ? detail.headers().etag : undefined;
		if (etag)
			await page.request.delete(`/api/v1/playlists/${id}`, { headers: { 'If-Match': etag } });
	}
});

test('LIBWS-16583 a playlist click on "/" opens that playlist', async ({ page }) => {
	const refusals: string[] = [];
	page.on('console', (msg) => {
		if (msg.text().includes('no command session')) refusals.push(msg.text());
	});
	await page.goto('/');
	await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
	await page.waitForSelector(TRACK_ROW, { timeout: 60_000 });

	const libraryIds = [
		...new Set(
			await page
				.locator(TRACK_ROW)
				.evaluateAll((rows) =>
					rows.map((row) => row.getAttribute('data-stable-id')).filter((id) => id)
				)
		)
	] as string[];
	expect(libraryIds.length, 'the fixture library needs two tracks').toBeGreaterThan(1);

	const name = `Root select ${Date.now()}`;
	await _createPlaylist(page, name, [libraryIds[0]]);
	const playlistRow = page.locator(PLAYLIST_ROW).filter({ hasText: name });
	await expect(playlistRow).toBeVisible({ timeout: 15_000 });

	await playlistRow.click();
	await expect(page.locator(TRACK_ROW)).toHaveCount(1, { timeout: 15_000 });
	await expect(page.locator(TRACK_ROW).first()).toHaveAttribute('data-stable-id', libraryIds[0]);

	await page.getByTestId('playlist-all-tracks').click();
	await expect
		.poll(async () => page.locator(TRACK_ROW).count(), { timeout: 15_000 })
		.toBeGreaterThan(1);
	expect(refusals, 'a browser command was refused on "/"').toEqual([]);
});
