// requirement: PERFMODE-13
// requirement: OPS-10
import { expect, test } from '@playwright/test';

/**
 * The start menu after the launch screen (Mon 16 Nov 2026), opted in with
 * ?launch=1 in a plain browser tab. Asserts the flow and DOM state only.
 */

test('if the launch screen does not hand over to the menu, or a key does not open a mode, then broken', async ({
	page
}) => {
	await page.goto('/performance?launch=1', { waitUntil: 'domcontentloaded' });
	await expect(page.getByTestId('launch-screen')).toHaveCount(0, { timeout: 45_000 });
	const menu = page.getByTestId('start-menu');
	await expect(menu).toBeVisible();
	const choices = menu.getByTestId('start-menu-choice');
	await expect(choices).toHaveText([/Practice/, /Gig/, /Library/, /Player/]);
	await expect(menu.locator('[aria-selected="true"]')).toHaveAttribute('data-mode', 'performance');
	await page.keyboard.press('ArrowRight');
	await expect(menu.locator('[aria-selected="true"]')).toHaveAttribute('data-mode', 'library');
	await page.keyboard.press('3');
	await expect(menu).toHaveCount(0);
	await expect(page).toHaveURL(/\/(\?.*)?$/);
});

test('if clicking a card is not the same switch as the dropdown (route and stored mode), then broken', async ({
	page
}) => {
	await page.goto('/performance?launch=1', { waitUntil: 'domcontentloaded' });
	const menu = page.getByTestId('start-menu');
	await expect(menu).toBeVisible({ timeout: 45_000 });
	await menu.locator('[data-mode="music-player"]').click();
	await expect(page).toHaveURL(/\/music-player/);
	await expect
		.poll(async () => (await (await page.request.get('/api/v1/ui-prefs')).json()).app_mode?.id)
		.toBe('music-player');
});
