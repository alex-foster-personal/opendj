/**
 * LIBUX-02 / LIBUX-01: with four decks on a laptop-sized window the library track
 * table keeps a floor of rows, and the Next / Recommended strips yield instead.
 *
 * [if] first launch at 1440x900 with four decks shows a track table under 3 rows tall [then STOP]
 * [if] the title cell of the first track row is covered by the strips or collapse bar [then STOP]
 * [if] the same holds at 1280x800 [then STOP] the floor only works on bigger windows
 */
import { expect, test, type Page } from '@playwright/test';
import { waitForPerformanceIpc } from './support/performance-ready';

async function bootFourDecks(page: Page, width: number, height: number): Promise<void> {
	await page.setViewportSize({ width, height });
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	await page
		.locator('.deck-layout-toggle')
		.getByRole('button', { name: 'MORE', exact: true })
		.click();
	await expect(page.locator('.perf-root')).not.toHaveClass(/deck-layout-less/);
	await expect(page.locator('[data-testid="track-row"]').first()).toBeAttached({ timeout: 30_000 });
	await page.waitForTimeout(400);
}

for (const [width, height] of [
	[1440, 900],
	[1280, 800]
] as const) {
	test(`four decks at ${width}x${height}: first track row is hit-testable`, async ({ page }) => {
		test.setTimeout(90_000);
		await bootFourDecks(page, width, height);
		const probe = await page.evaluate(() => {
			const row = document.querySelector<HTMLElement>('[data-testid="track-row"]');
			const wrap = document.querySelector<HTMLElement>('.table-wrap');
			if (row === null || wrap === null) throw new Error('no track row or table-wrap');
			const r = row.getBoundingClientRect();
			const x = r.left + Math.min(200, r.width / 2);
			const y = r.top + r.height / 2;
			const hit = document.elementFromPoint(x, y);
			return {
				wrapHeight: wrap.getBoundingClientRect().height,
				rowHeight: r.height,
				hitInsideRow: hit !== null && row.contains(hit),
				hitClass: hit?.className?.toString() ?? null
			};
		});
		expect(probe.wrapHeight, JSON.stringify(probe)).toBeGreaterThanOrEqual(3 * probe.rowHeight);
		expect(probe.hitInsideRow, JSON.stringify(probe)).toBe(true);
	});
}
