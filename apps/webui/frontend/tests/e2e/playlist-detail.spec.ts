/**
 * Playlist detail browser coverage (#859).
 *
 * The production-artifact fixture seeds two real StateWriter playlists: one
 * with the generated fixture tracks and one empty. This opens both detail
 * routes and verifies the user-visible, honest "diff not computed" state.
 *
 * Acceptance tests:
 *
 * - [if] the fixture has a populated playlist [then ⛔️] its detail page does
 *   not render the playlist name and the explicit not-computed message.
 * - [if] the fixture has an empty playlist [then ⛔️] its detail page does not
 *   render the playlist name and the explicit not-computed message.
 */
import { expect, test } from '@playwright/test';

const NOT_COMPUTED_MESSAGE = 'Rekordbox/djay sync diff not computed for this playlist.';

test('playlist detail: populated and empty playlists render the honest diff state', async ({
	page
}) => {
	for (const playlist of [
		{ id: 'e2e-fixture-populated', name: 'E2E Fixture Set' },
		{ id: 'e2e-fixture-empty', name: 'E2E Empty Set' }
	]) {
		const response = await page.goto(`/playlist/${playlist.id}`);
		expect(response?.status(), `playlist route did not load for ${playlist.id}`).toBe(200);
		await expect(page.getByRole('heading', { name: playlist.name })).toBeVisible();
		await expect(page.getByText(NOT_COMPUTED_MESSAGE, { exact: true })).toBeVisible();
	}
});

// requirement: SET-04
// [if] populated detail drops the sync diff message [then] the honest copy is gone, [else stop].
test('playlist detail: populated route keeps the not-computed sync message', async ({ page }) => {
	const response = await page.goto('/playlist/e2e-fixture-populated');
	expect(response?.status()).toBe(200);
	await expect(page.getByText(NOT_COMPUTED_MESSAGE, { exact: true })).toBeVisible();
});

// requirement: SET-04
// [if] populated detail opens [then] PLAY IT pin groups and the Closer combobox show, [else stop].
test('playlist detail: PLAY IT pin pickers are visible on populated playlist', async ({ page }) => {
	const response = await page.goto('/playlist/e2e-fixture-populated');
	expect(response?.status()).toBe(200);
	const playIt = page.locator('section.play-it');
	await expect(playIt.getByRole('heading', { name: 'PLAY IT' })).toBeVisible();
	await expect(playIt.getByRole('group', { name: 'Peak pins' })).toBeVisible();
	await expect(playIt.getByRole('group', { name: 'Viable openers' })).toBeVisible();
	await expect(playIt.getByRole('combobox', { name: 'Closer' })).toBeVisible();
});

// requirement: SET-04
// [if] WebKit cannot find the Closer combobox by role [then] the pin picker gate fails, [else stop].
test('playlist detail: Closer pin picker is the PLAY IT combobox', async ({ page }) => {
	const response = await page.goto('/playlist/e2e-fixture-populated');
	expect(response?.status()).toBe(200);
	const closer = page.locator('section.play-it').getByRole('combobox', { name: 'Closer' });
	await expect(closer).toBeVisible();
	await expect(closer).toBeEnabled();
});
