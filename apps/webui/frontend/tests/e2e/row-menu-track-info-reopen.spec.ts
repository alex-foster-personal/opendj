/**
 * requirement: TOPVIEW-05
 *
 * Track info from a library row menu on /performance opens the overlay every
 * time, not just the first. The menu runs its item on the capture-phase
 * pointerdown, so once the overlay chunk is cached the overlay mounted inside
 * that same pointerdown and its own outside-click dismiss closed it at once.
 *
 * Regression lines:
 * - if Track info, Esc, then Track info on another row does not show that row's record then broken
 * - if closing the overlay before its record loads throws a page error then broken
 */
import { expect, test, type Page } from '@playwright/test';

const OVERLAY = '[data-testid="track-info-overlay"]';
const ROWS = '[data-testid="track-row"]';

async function openTrackInfoFromRow(page: Page, index: number): Promise<string> {
	const row = page.locator(ROWS).nth(index);
	const sid = await row.getAttribute('data-stable-id');
	expect(sid, 'the fixture library exposes the row').toBeTruthy();
	await row.click({ button: 'right' });
	await page
		.getByRole('menuitem', { name: /^Track info$/ })
		.first()
		.click();
	return sid!;
}

async function expectRecordFor(page: Page, stableId: string): Promise<void> {
	const title = await page.evaluate(
		async (id) => (await (await fetch(`/api/v1/tracks/${id}`)).json()).title as string,
		stableId
	);
	await expect(page.locator(OVERLAY)).toBeVisible();
	await expect(page.locator(`${OVERLAY} [data-testid="track-info-title"]`)).toHaveText(title, {
		timeout: 30_000
	});
}

test('row menu Track info reopens after Esc, with no page error', async ({ page }) => {
	const errors: string[] = [];
	page.on('pageerror', (err) => errors.push(err.message));
	await page.setViewportSize({ width: 1700, height: 1000 });
	await page.goto('/performance?muted=1');
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	await expect.poll(async () => page.locator(ROWS).count(), { timeout: 30_000 }).toBeGreaterThan(2);

	const first = await openTrackInfoFromRow(page, 0);
	await expectRecordFor(page, first);
	await page.keyboard.press('Escape');
	await expect(page.locator(OVERLAY)).toHaveCount(0);

	// The chunk is cached now: this open mounts inside the menu pointerdown.
	const second = await openTrackInfoFromRow(page, 2);
	await expectRecordFor(page, second);
	// Close before the next record lands: its pending load must not throw.
	await page.keyboard.press('Escape');
	await openTrackInfoFromRow(page, 1);
	await page.keyboard.press('Escape');
	await expect(page.locator(OVERLAY)).toHaveCount(0);
	await page.waitForTimeout(1500);
	expect(errors).toEqual([]);
});
