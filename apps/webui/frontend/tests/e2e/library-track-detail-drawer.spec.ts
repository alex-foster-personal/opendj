// requirement: TRACKDRAWER-16488
// [if] a track plays in the library preview and the inspector's full-details link is clicked
//   [then] the record opens in a drawer over the desk, the URL stays on the library and the
//   preview keeps playing with its playhead moving forward [⛔️ if it navigates or the music stops]
// [if] the drawer is closed with Esc [then] the library list is at the same scroll position and
//   the same row is selected [⛔️ if the scroll or selection moved]
// [if] the drawer is closed with its Back button [then] the same holds, and agents read and
//   drive the same drawer through window.musicDjToolsTrackDetail [else stop]
// requirement: TRACKINFO-16560
// [if] a library row is right-clicked and Track info is chosen [then] the details drawer opens
//   for that row's track and the URL stays on the library [⛔️ if nothing visible happens]
import { expect, test, type Page } from '@playwright/test';

import { spendBootLanding } from './support/boot-landing';

const ROW = '[data-testid="track-row"]';

const _preview = (page: Page) =>
	page.evaluate(() => window.musicDjToolsLibraryPreview?.query() ?? null);

const _listScrollTop = (page: Page) =>
	page.evaluate(() => {
		const wrap = document.querySelector('[data-testid="library-workspace"] .table-wrap');
		if (!(wrap instanceof HTMLElement))
			throw new Error('library list scroller .table-wrap missing');
		return wrap.scrollTop;
	});

async function _expectPreviewAdvancing(
	page: Page,
	stableId: string,
	fromMs: number
): Promise<number> {
	await expect
		.poll(
			async () => {
				const p = await _preview(page);
				return (
					p !== null &&
					p.stable_id === stableId &&
					p.status === 'playing' &&
					p.position_ms > fromMs + 500
				);
			},
			{
				message: 'the library preview stopped or stalled while the track details were open',
				timeout: 15_000
			}
		)
		.toBe(true);
	return (await _preview(page))?.position_ms ?? -1;
}

test.describe('TRACKDRAWER-16488 track details open in place over the library', () => {
	test.beforeEach(async ({ page }) => {
		await spendBootLanding(page);
	});

	test('playback continues and Esc or Back returns to the same scroll and selection', async ({
		page
	}) => {
		await page.goto('/');
		await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
		await expect(page.locator(ROW).first()).toBeVisible({ timeout: 30_000 });

		// Scroll as far as the fixture allows, then select a row that is on screen.
		await page.evaluate(() => {
			const wrap = document.querySelector('[data-testid="library-workspace"] .table-wrap');
			if (wrap instanceof HTMLElement) wrap.scrollTop = Math.min(240, wrap.scrollHeight);
		});
		const scrolled = await _listScrollTop(page);
		const rows = page.locator(ROW);
		const pick = rows.nth(Math.min(2, (await rows.count()) - 1));
		const stableId = await pick.getAttribute('data-stable-id');
		if (!stableId) throw new Error('picked row is missing data-stable-id');
		await pick.locator('td.c-title').click();
		const title = await page.getByTestId('inspector-title').textContent();

		const play = page.getByTestId('library-preview-play');
		await expect(play, 'the picked fixture row must have local audio').toBeEnabled();
		await play.click();
		await expect(play).toHaveAttribute('data-preview-status', 'playing', { timeout: 30_000 });
		const before = (await _preview(page))?.position_ms ?? -1;
		const scrollBefore = await _listScrollTop(page);
		expect(scrollBefore).toBe(scrolled);

		// Open through the inspector link: a drawer, not a page.
		await page.getByRole('link', { name: 'Open full track details' }).click();
		const drawer = page.getByTestId('track-detail-drawer');
		await expect(drawer).toBeVisible({ timeout: 30_000 });
		await expect(drawer.locator('h2')).toBeVisible({ timeout: 30_000 });
		await expect(page).toHaveURL((url) => url.pathname === '/');
		await expect(page.getByTestId('track-detail-back')).toBeFocused();
		expect(await page.evaluate(() => window.musicDjToolsTrackDetail?.query())).toEqual({
			open: true,
			stable_id: stableId
		});
		const during = await _expectPreviewAdvancing(page, stableId, before);

		// Esc closes it; nothing under it moved.
		await page.keyboard.press('Escape');
		await expect(drawer).toHaveCount(0);
		expect(await _listScrollTop(page)).toBe(scrollBefore);
		await expect(page.getByTestId('inspector-title')).toHaveText(title ?? '');
		await expect(page.getByTestId('library-selection-count')).toHaveText('1 selected');
		const afterEsc = await _expectPreviewAdvancing(page, stableId, during);

		// The Back button does the same.
		await page.getByRole('link', { name: 'Open full track details' }).click();
		await expect(drawer).toBeVisible({ timeout: 30_000 });
		await page.getByTestId('track-detail-back').click();
		await expect(drawer).toHaveCount(0);
		expect(await _listScrollTop(page)).toBe(scrollBefore);
		await expect(page.getByTestId('inspector-title')).toHaveText(title ?? '');
		await _expectPreviewAdvancing(page, stableId, afterEsc);

		// Agent parity: the same drawer through its IPC.
		await page.evaluate((id) => window.musicDjToolsTrackDetail?.open(id), stableId);
		await expect(drawer).toBeVisible();
		await page.evaluate(() => window.musicDjToolsTrackDetail?.close());
		await expect(drawer).toHaveCount(0);
	});

	test('row menu Track info opens the details drawer', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByTestId('library-workspace')).toBeVisible({ timeout: 30_000 });
		const row = page.locator(ROW).first();
		await expect(row).toBeVisible({ timeout: 30_000 });
		const stableId = await row.getAttribute('data-stable-id');
		if (!stableId) throw new Error('first row is missing data-stable-id');

		await row.locator('td.c-title').click({ button: 'right' });
		await page.getByRole('menuitem', { name: 'Track info' }).click();

		const drawer = page.getByTestId('track-detail-drawer');
		await expect(drawer, 'Track info from the row menu must open the drawer').toBeVisible({
			timeout: 30_000
		});
		await expect(page).toHaveURL((url) => url.pathname === '/');
		expect(await page.evaluate(() => window.musicDjToolsTrackDetail?.query())).toEqual({
			open: true,
			stable_id: stableId
		});
		await page.keyboard.press('Escape');
		await expect(drawer).toHaveCount(0);
	});
});
